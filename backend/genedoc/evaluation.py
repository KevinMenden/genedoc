"""Evaluation harness (M3): run the public corpus on several models and compare them.

  python -m genedoc.cli eval --models openrouter:anthropic/claude-haiku-5.5 openrouter:anthropic/claude-sonnet-5.5 \\
      openrouter:google/gemini-3.8-flash [--cases ID ...] [--held-out | --no-held-out] [--repeats N] [--out DIR]
  python -m genedoc.cli eval-report DIR [DIR ...]

Each run (case x model x repeat) seeds a fresh copy of the case in its own database (data/eval.sqlite, so the
UI's case list stays clean), runs phenotype -> analyse -> report headlessly (the simulated doctor confirms every
proposed term) and scores the result against the phenopacket. One JSON line per run goes to DIR/results.jsonl,
together with the model, prompt version, corpus version and git commit; DIR/manifest.json describes the batch and
DIR/report.md is the comparison table. Rerunning with the same --out resumes: runs already in results.jsonl are
skipped (failed ones too, unless --retry-errors).

Tool calls go through the on-disk HTTP cache (data/cache), so a rerun of the same model, prompt and corpus hits
the same VEP, gnomAD and NCBI answers; only the model's own output varies, which --repeats measures.

`baseline:phenotype` is a pseudo-model without an LLM: it confirms the *published* observed HPO terms (an oracle
phenotype), annotates and filters the VCF like the agent's tools do and takes the top 10 by phenotype score. It
shows how much of the ranking the agent adds over plain phenotype matching with perfect extraction.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import statistics
import subprocess
import time
import traceback
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Iterable

from . import cases, db
from .config import settings

CORPUS_DIR = Path(__file__).resolve().parent.parent / "demo" / "cases"
BASELINE = "baseline:phenotype"
DEFAULT_STEPS = ["phenotype", "analyse", "report"]
RETRY_DELAY_S = 10.0  # times the attempt number, before retrying a run after a rate limit or outage


# ---------------- versions ----------------

def git_commit() -> str:
    """HEAD, with '+dirty' if tracked files have uncommitted changes."""
    root = Path(__file__).resolve().parents[2]
    try:
        head = subprocess.run(["git", "rev-parse", "--short=12", "HEAD"], cwd=root, capture_output=True,
                              text=True, check=True).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=root,
                               capture_output=True, text=True).stdout.strip()
        return head + ("+dirty" if dirty else "")
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def prompt_version() -> str:
    """Hash of what the model is given: system prompt, step prompts and the tool definitions."""
    from .agent.prompts import STEP_PROMPTS, SYSTEM_PROMPT
    from .agent.tools import toolset

    tools = []
    for name, tool in sorted(toolset.tools.items()):
        schema = getattr(getattr(tool, "function_schema", None), "json_schema", None)
        tools.append([name, tool.description, schema])
    blob = json.dumps([SYSTEM_PROMPT, STEP_PROMPTS, tools], sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(blob.encode()).hexdigest()[:12]


def corpus_version(case_files: Iterable[Path]) -> str:
    h = hashlib.sha256()
    for f in sorted(case_files):
        meta = json.loads(f.read_text())
        for p in (f, f.parent / meta["phenopacket"], f.parent / meta["background"]):
            h.update(p.name.encode())
            h.update(p.read_bytes())
    return h.hexdigest()[:12]


# ---------------- corpus ----------------

def corpus_files(case_ids: list[str] | None = None, held_out: bool | None = None) -> list[Path]:
    """Case files of the corpus, optionally a subset by id (file stem, e.g. PMID_25142838_P2) or held-out flag."""
    files = sorted(CORPUS_DIR.glob("*.case.json"))
    by_id = {f.name.removesuffix(".case.json"): f for f in files}
    if case_ids:
        unknown = [c for c in case_ids if c not in by_id]
        if unknown:
            raise SystemExit(f"unknown case ids: {', '.join(unknown)}\nknown: {', '.join(by_id)}")
        files = [by_id[c] for c in case_ids]
    if held_out is not None:
        files = [f for f in files if bool(json.loads(f.read_text()).get("held_out")) == held_out]
    return files


def case_name(case_file: Path) -> str:
    return case_file.name.removesuffix(".case.json")


# ---------------- one run ----------------

def run_key(case: str, model_id: str, repeat: int) -> str:
    return f"{case}|{model_id}|{repeat}"


def _transient(e: BaseException) -> bool:
    """Rate limits, overloaded or unreachable APIs: worth another attempt on a fresh copy of the case."""
    import httpx
    from pydantic_ai.exceptions import ModelHTTPError

    if isinstance(e, ModelHTTPError):
        return e.status_code in (408, 409, 429) or e.status_code >= 500
    return isinstance(e, (httpx.TransportError, asyncio.TimeoutError))


async def _run_baseline(case_id: str) -> None:
    from .agent.tools import Deps, annotate_variants, filter_variants

    truth = cases.get_case(case_id)["ground_truth"]
    for t in truth["hpo_terms"]:
        if not t["excluded"]:
            cases.upsert_hpo(case_id, t["hpo_id"], t["label"], "confirmed", "doctor")
    ctx = SimpleNamespace(deps=Deps(case_id=case_id))
    await annotate_variants(ctx)  # type: ignore[arg-type]
    rows = (await filter_variants(ctx, max_af=0.01, min_impact="MODERATE", limit=10))["variants"]  # type: ignore[arg-type]
    cases.replace_candidates(case_id, [{"variant_id": r["variant_id"], "gene": r["gene"], "acmg_evidence": []}
                                       for r in rows])


async def run_one(case_file: Path, model_id: str, repeat: int, steps: list[str], verbose: bool = False,
                  attempts: int = 2) -> dict[str, Any]:
    """Seed a fresh copy of the case, run the steps with the model, score it. Never raises for a model or tool
    failure: the error goes into the record (failure rate is one of the things we compare)."""
    from .cli import new_totals, run_case
    from .main import seed_public_case
    from .scoring import score_case

    meta = json.loads(case_file.read_text())
    rec: dict[str, Any] = {
        "key": run_key(case_name(case_file), model_id, repeat), "case": case_name(case_file), "model": model_id,
        "repeat": repeat, "difficulty": meta.get("difficulty"), "held_out": bool(meta.get("held_out")),
        "published": meta.get("published"), "steps": steps,
        "git_commit": git_commit(), "prompt_version": prompt_version(),
        "effort": settings.effort, "max_turns": settings.max_turns,
        "started_at": db.now(),
    }
    for attempt in range(1, attempts + 1):
        case = seed_public_case(case_file)
        cid = case["id"]
        totals = new_totals(model_id)
        t0 = time.monotonic()
        error = None
        try:
            if model_id == BASELINE:
                await _run_baseline(cid)
                totals["steps_done"] = ["analyse"]
            else:
                await run_case(cid, steps, verbose=verbose, model_id=model_id, totals=totals)
        except Exception as e:  # noqa: BLE001 - recorded, not swallowed
            error = e
        wall = time.monotonic() - t0
        if error is not None and _transient(error) and attempt < attempts:
            print(f"  {rec['key']}: transient error ({type(error).__name__}: {str(error)[:120]}), retrying",
                  flush=True)
            await asyncio.sleep(RETRY_DELAY_S * attempt)
            continue
        break
    rec.update({
        "db_case_id": cid, "attempts": attempt,
        "status": "ok" if error is None else "error",
        "error": None if error is None else f"{type(error).__name__}: {error}"[:2000],
        "error_traceback": None if error is None else "".join(traceback.format_exception(error))[-4000:],
        "seconds": round(wall, 1),
        **{k: totals[k] for k in ("input_tokens", "output_tokens", "cache_read_tokens", "requests", "cost_usd",
                                  "tool_retries", "retries_by_tool", "steps_done")},
        "finished_at": db.now(),
    })
    try:
        score = score_case(cid)
    except Exception as e:  # noqa: BLE001
        score = {"score_error": f"{type(e).__name__}: {e}"}
    score.pop("case_id", None)
    score.pop("source", None)
    if model_id == BASELINE:  # oracle phenotype and no ACMG evidence: these metrics do not apply
        for k in [k for k in score if k.startswith(("hpo_", "acmg_", "report_"))] + ["causal_acmg_class"]:
            score[k] = None
    rec["score"] = score
    return rec


# ---------------- batch ----------------

def load_results(out_dir: Path) -> list[dict[str, Any]]:
    """Records of one batch directory, the latest one per run key (a retried run replaces its failed record)."""
    path = out_dir / "results.jsonl"
    if not path.exists():
        return []
    latest: dict[str, dict[str, Any]] = {}
    for line in path.read_text().splitlines():
        if line.strip():
            r = json.loads(line)
            latest[r["key"]] = r
    return list(latest.values())


@dataclass
class Batch:
    out_dir: Path
    models: list[str]
    case_files: list[Path]
    repeats: int = 1
    steps: list[str] | None = None
    jobs: int = 1
    retry_errors: bool = False
    verbose: bool = False
    attempts: int = 2


def _write_manifest(b: Batch, steps: list[str]) -> dict[str, Any]:
    path = b.out_dir / "manifest.json"
    now = {"git_commit": git_commit(), "prompt_version": prompt_version(),
           "corpus_version": corpus_version(b.case_files), "at": db.now()}
    if path.exists():
        man = json.loads(path.read_text())
        changed = [k for k in ("git_commit", "prompt_version", "corpus_version") if man.get(k) != now[k]]
        if changed:
            print(f"warning: resuming with a different {', '.join(changed)} than the batch started with; "
                  "the report flags mixed versions", flush=True)
        man.setdefault("resumed", []).append(now)
        man["models"] = list(dict.fromkeys(man.get("models", []) + b.models))
        man["cases"] = list(dict.fromkeys(man.get("cases", []) + [case_name(f) for f in b.case_files]))
        man["repeats"] = max(man.get("repeats", 1), b.repeats)
    else:
        man = {**{k: v for k, v in now.items() if k != "at"}, "started_at": now["at"], "models": b.models,
               "cases": [case_name(f) for f in b.case_files], "repeats": b.repeats, "steps": steps,
               "effort": settings.effort, "max_turns": settings.max_turns, "db": str(settings.db_path)}
    path.write_text(json.dumps(man, indent=2))
    return man


async def run_batch(b: Batch) -> list[dict[str, Any]]:
    steps = b.steps or DEFAULT_STEPS
    b.out_dir.mkdir(parents=True, exist_ok=True)
    manifest = _write_manifest(b, steps)
    done = {r["key"]: r for r in load_results(b.out_dir)}
    todo = [(f, m, r) for m in b.models for r in range(1, b.repeats + 1) for f in b.case_files
            if not (run_key(case_name(f), m, r) in done
                    and (done[run_key(case_name(f), m, r)]["status"] == "ok" or not b.retry_errors))]
    n_skip = len(b.models) * b.repeats * len(b.case_files) - len(todo)
    print(f"{len(todo)} runs to do" + (f", {n_skip} already in {b.out_dir / 'results.jsonl'}" if n_skip else ""),
          flush=True)

    sem = asyncio.Semaphore(max(1, b.jobs))
    results_path = b.out_dir / "results.jsonl"
    counter = {"n": 0}

    async def one(f: Path, m: str, r: int) -> None:
        async with sem:
            rec = await run_one(f, m, r, steps, verbose=b.verbose, attempts=b.attempts)
            with results_path.open("a") as fh:  # one line per finished run: an interrupted batch resumes here
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            counter["n"] += 1
            s = rec["score"]
            rank = s.get("causal_gene_rank")
            cost = f"${rec['cost_usd']:.3f}" if rec.get("cost_usd") is not None else "-"
            print(f"[{counter['n']}/{len(todo)}] {rec['key']}: {rec['status']}, gene rank {rank or '-'}, "
                  f"{cost}, {rec['seconds']:.0f} s" + (f"  ({rec['error'][:100]})" if rec["error"] else ""),
                  flush=True)

    await asyncio.gather(*(one(f, m, r) for f, m, r in todo))
    records = load_results(b.out_dir)
    (b.out_dir / "report.md").write_text(report_markdown(records, [manifest]))
    return records


# ---------------- aggregation ----------------

def _ratio(pair: Any) -> float | None:
    if not pair or pair[1] == 0:
        return None
    return pair[0] / pair[1]


def _mean(xs: Iterable[float | None]) -> float | None:
    vals = [x for x in xs if x is not None]
    return sum(vals) / len(vals) if vals else None


def aggregate(records: list[dict[str, Any]]) -> dict[str, Any]:
    """Per-group numbers. Ranking rates count every run, failed runs as misses; quality means (HPO, sections)
    are over runs where that step finished; cost and time are over all runs."""
    n = len(records)
    s = [r["score"] for r in records]
    ok = [r for r in records if r["status"] == "ok"]
    rank = [x.get("causal_gene_rank") for x in s]
    pheno = [r["score"] for r in records if "phenotype" in r.get("steps_done", [])]
    report = [r["score"] for r in records if "report" in r.get("steps_done", [])]
    acmg = [x.get("acmg_agrees") for x in s if x.get("acmg_agrees") is not None]
    plp = [x.get("acmg_plp_agrees") for x in s if x.get("acmg_plp_agrees") is not None]
    costs = [r["cost_usd"] for r in records if r.get("cost_usd") is not None]
    return {
        "runs": n, "failed": n - len(ok), "failure_rate": (n - len(ok)) / n if n else None,
        "top1": sum(1 for x in rank if x == 1), "top3": sum(1 for x in rank if x and x <= 3),
        "top10": sum(1 for x in rank if x and x <= 10), "not_found": sum(1 for x in rank if not x),
        "variant_top10": sum(1 for x in s if x.get("all_variants_top10")),
        "hpo_recall": _mean(_ratio(x.get("hpo_observed_recall")) for x in pheno),
        "hpo_precision": _mean(_ratio(x.get("hpo_observed_precision")) for x in pheno),
        "excl_recall": _mean(_ratio(x.get("hpo_excluded_recall")) for x in pheno),
        "excl_precision": _mean(_ratio(x.get("hpo_excluded_precision")) for x in pheno),
        "polarity_errors": _mean(x.get("hpo_polarity_errors") for x in pheno),
        "acmg_agree": (sum(acmg), len(acmg)) if acmg else None,
        "acmg_plp": (sum(plp), len(plp)) if plp else None,
        "sections": _mean(x.get("report_sections_filled") for x in report),
        "sections_total": max((x.get("report_sections_total") or 0 for x in report), default=0),
        "retries": _mean(r.get("tool_retries") for r in records),
        "cost_mean": _mean(costs), "cost_total": sum(costs) if costs else None, "cost_runs": len(costs),
        "seconds_mean": _mean(r.get("seconds") for r in records),
        "tokens_in_mean": _mean(r.get("input_tokens") for r in records),
        "tokens_out_mean": _mean(r.get("output_tokens") for r in records),
    }


def by_model(records: list[dict[str, Any]], models: list[str] | None = None) -> dict[str, dict[str, Any]]:
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in records:
        groups[r["model"]].append(r)
    order = [m for m in (models or []) if m in groups] + sorted(m for m in groups if m not in (models or []))
    return {m: aggregate(groups[m]) for m in order}


def repeat_spread(records: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Per model: top-1 rate and mean HPO recall of each repeat, to see run-to-run variance."""
    out = {}
    for m, recs in sorted(_group(records, "model").items()):
        reps = _group(recs, "repeat")
        if len(reps) < 2:
            continue
        top1 = [aggregate(v)["top1"] / len(v) for v in reps.values()]
        rec = [aggregate(v)["hpo_recall"] for v in reps.values()]
        rec = [x for x in rec if x is not None]
        # Cases whose gene rank differs between repeats.
        per_case = _group(recs, "case")
        unstable = sorted(c for c, v in per_case.items() if len({x["score"].get("causal_gene_rank") for x in v}) > 1)
        out[m] = {"repeats": len(reps), "top1": top1, "hpo_recall": rec, "unstable_cases": unstable}
    return out


def _group(records: list[dict[str, Any]], key: str) -> dict[Any, list[dict[str, Any]]]:
    g: dict[Any, list[dict[str, Any]]] = defaultdict(list)
    for r in records:
        g[r[key]].append(r)
    return g


# ---------------- report ----------------

def _pct(x: float | None) -> str:
    return "–" if x is None else f"{100 * x:.0f}%"


def _frac(k: int, n: int) -> str:
    return f"{k}/{n} ({100 * k / n:.0f}%)" if n else "–"


def _money(x: float | None) -> str:
    return "–" if x is None else f"${x:.3f}"


def _sd(xs: list[float]) -> str:
    return f"{statistics.pstdev(xs) * 100:.0f} pp" if len(xs) > 1 else "–"


def _model_table(stats: dict[str, dict[str, Any]]) -> list[str]:
    lines = [
        "| Model | Runs | Failed | Top-1 | Top-3 | Top-10 | Not found | HPO recall | HPO precision | Excluded recall "
        "| Excluded precision | Polarity errors | ACMG = expected | ACMG P/LP agrees | Report sections | Tool retries "
        "| Cost / case | Cost total | Time / case |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for m, a in stats.items():
        n = a["runs"]
        cost_note = "" if a["cost_runs"] in (0, n) else f" ({a['cost_runs']} of {n} runs)"
        lines.append("| " + " | ".join([
            f"`{m}`", str(n), str(a["failed"]), _frac(a["top1"], n), _frac(a["top3"], n), _frac(a["top10"], n),
            str(a["not_found"]), _pct(a["hpo_recall"]), _pct(a["hpo_precision"]), _pct(a["excl_recall"]),
            _pct(a["excl_precision"]),
            "–" if a["polarity_errors"] is None else f"{a['polarity_errors']:.1f}",
            _frac(*a["acmg_agree"]) if a["acmg_agree"] else "–",
            _frac(*a["acmg_plp"]) if a["acmg_plp"] else "–",
            "–" if a["sections"] is None else f"{a['sections']:.1f}/{a['sections_total']}",
            "–" if a["retries"] is None else f"{a['retries']:.1f}",
            _money(a["cost_mean"]), _money(a["cost_total"]) + cost_note,
            "–" if a["seconds_mean"] is None else f"{a['seconds_mean']:.0f} s",
        ]) + " |")
    return lines


def _rank_cell(recs: list[dict[str, Any]]) -> str:
    cells = []
    for r in sorted(recs, key=lambda r: r["repeat"]):
        rank = r["score"].get("causal_gene_rank")
        cells.append(str(rank) if rank else ("err" if r["status"] == "error" else "–"))
    return ", ".join(cells)


def report_markdown(records: list[dict[str, Any]], manifests: list[dict[str, Any]] | None = None) -> str:
    models = list(dict.fromkeys(m for man in (manifests or []) for m in man.get("models", [])))
    models += sorted({r["model"] for r in records} - set(models))
    cases_ = sorted({r["case"] for r in records})
    commits = sorted({r.get("git_commit") for r in records})
    prompts = sorted({r.get("prompt_version") for r in records})
    corpus = sorted({man.get("corpus_version") for man in (manifests or []) if man.get("corpus_version")})
    repeats = max((r["repeat"] for r in records), default=0)

    out = ["# GeneDoc model comparison", ""]
    out.append(f"{len(cases_)} cases × {len(models)} models × {repeats} repeat{'s' if repeats != 1 else ''} = "
               f"{len(records)} runs. Git {', '.join(map(str, commits))}; prompt version "
               f"{', '.join(map(str, prompts))}" + (f"; corpus {', '.join(corpus)}" if corpus else "") + ".")
    if len(commits) > 1 or len(prompts) > 1:
        out.append("")
        out.append("**Mixed versions:** these runs come from more than one commit or prompt version; compare with care.")
    out += ["", "Ranking rates count every run (a failed run counts as not found). HPO numbers are means per run "
            "over runs that finished the phenotype step; a broader or narrower term counts as a match. Polarity "
            "errors are terms extracted with the wrong sign (a negated finding taken as present, or the reverse), "
            "per run. ACMG compares the class computed for the causal variant with the published class; a causal "
            "variant that was not saved counts as a disagreement. Cost is what OpenRouter billed.", ""]

    out += ["## All cases", ""] + _model_table(by_model(records, models))
    held = [r for r in records if r.get("held_out")]
    if held and len(held) < len(records):
        out += ["", "## Held-out cases (published 2026, after the models' training data)", ""]
        out += _model_table(by_model(held, models))
        out += ["", "## Cases published before 2026", ""]
        out += _model_table(by_model([r for r in records if not r.get("held_out")], models))

    out += ["", "## Top-1 / top-10 by difficulty", "", "| Model | " + " | ".join(("easy", "medium", "hard")) + " |",
            "|---|---:|---:|---:|"]
    for m in models:
        cells = []
        for d in ("easy", "medium", "hard"):
            rs = [r for r in records if r["model"] == m and r.get("difficulty") == d]
            a = aggregate(rs) if rs else None
            cells.append(f"{a['top1']} / {a['top10']} of {a['runs']}" if a else "–")
        out.append(f"| `{m}` | " + " | ".join(cells) + " |")

    out += ["", "## Causal gene rank per case", "",
            "Rank of the causal gene among the saved candidates, one number per repeat; – not saved, err failed run.",
            "", "| Case | Gene | Difficulty | Held out | " + " | ".join(f"`{m}`" for m in models) + " |",
            "|---|---|---|---|" + "---|" * len(models)]
    for c in cases_:
        rs = [r for r in records if r["case"] == c]
        first = rs[0]
        genes = ", ".join(first["score"].get("true_genes") or [])
        cells = [_rank_cell([r for r in rs if r["model"] == m]) or " " for m in models]
        out.append(f"| {c} | {genes} | {first.get('difficulty') or ''} | {'yes' if first.get('held_out') else ''} | "
                   + " | ".join(cells) + " |")

    spread = repeat_spread(records)
    if spread:
        out += ["", "## Run-to-run variance", "", "| Model | Repeats | Top-1 rate per repeat | SD | "
                "HPO recall per repeat | Cases whose rank changed |", "|---|---:|---|---:|---|---|"]
        for m, v in spread.items():
            out.append(f"| `{m}` | {v['repeats']} | {', '.join(_pct(x) for x in v['top1'])} | {_sd(v['top1'])} | "
                       f"{', '.join(_pct(x) for x in v['hpo_recall'])} | {', '.join(v['unstable_cases']) or 'none'} |")

    errors = [r for r in records if r["status"] == "error"]
    if errors:
        out += ["", "## Failed runs", ""]
        for r in sorted(errors, key=lambda r: r["key"]):
            out.append(f"- `{r['key']}` after {', '.join(r.get('steps_done') or []) or 'no step'}: "
                       f"{(r['error'] or '').splitlines()[0][:200]}")
    out.append("")
    return "\n".join(out)


def report_from_dirs(dirs: list[Path]) -> str:
    records, manifests = [], []
    for d in dirs:
        records += load_results(d)
        if (d / "manifest.json").exists():
            manifests.append(json.loads((d / "manifest.json").read_text()))
    return report_markdown(records, manifests)


def default_out_dir() -> Path:
    return settings.data_dir / "eval" / datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
