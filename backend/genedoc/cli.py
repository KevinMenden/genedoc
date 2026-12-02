"""Headless runs without the UI, for development and evaluation.

  python -m genedoc.cli list
  python -m genedoc.cli run CASE_ID [--steps phenotype analyse report]
  python -m genedoc.cli score CASE_ID
  python -m genedoc.cli import-public demo/cases/NAME.case.json
  python -m genedoc.cli eval --models MODEL [MODEL ...] [--cases ID ...] [--repeats N] [--out DIR]
  python -m genedoc.cli eval-report DIR [DIR ...]

`eval` runs the public corpus on several models and writes results and a comparison table; see genedoc/evaluation.py.

The bundled demo and public cases are seeded on first use, as the server does at startup.

In headless runs the doctor is simulated: after the phenotype step, every term the agent proposed is confirmed.
Set GENEDOC_MODEL=test for a dry run of the plumbing without an API key.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import time
from pathlib import Path

from pydantic_ai import FunctionToolCallEvent, FunctionToolResultEvent, PartDeltaEvent, PartStartEvent, TextPart, TextPartDelta
from pydantic_ai.messages import ModelMessage, ModelResponse, RetryPromptPart

from . import cases, db
from .agent.agent import agent, model, model_settings, usage_limits
from .agent.prompts import STEP_PROMPTS
from .agent.tools import Deps
from .config import settings
from .scoring import score_case


def _confirm_proposed(case_id: str) -> int:
    n = 0
    for t in cases.list_hpo(case_id):
        if t["status"] == "proposed":
            cases.upsert_hpo(case_id, t["hpo_id"], t["label"], "confirmed", t["source"], t["evidence"], t["label_de"], bool(t["excluded"]))
            n += 1
    return n


def new_totals(model_id: str) -> dict:
    return {"model": model_id, "input_tokens": 0, "output_tokens": 0, "cache_read_tokens": 0, "requests": 0,
            "cost_usd": None, "seconds": 0.0, "tool_retries": 0, "retries_by_tool": {}, "steps_done": []}


async def run_case(case_id: str, steps: list[str], verbose: bool = True, model_id: str | None = None,
                   totals: dict | None = None) -> dict:
    """Run the steps on one case. `model_id` overrides GENEDOC_MODEL. Pass `totals` (from new_totals) to keep the
    usage of the finished steps when a later step fails: it is updated in place after each step."""
    model_id = model_id or settings.model
    history: list[ModelMessage] = []
    deps = Deps(case_id=case_id)  # shared across steps so fetched PMIDs stay citable
    if totals is None:
        totals = new_totals(model_id)
    for step in steps:
        t0 = time.monotonic()
        run_id = cases.create_run(case_id, f"cli:{step}", STEP_PROMPTS[step], model_id)
        if verbose:
            print(f"\n=== {step} ===", flush=True)
        result = None
        async with agent.run_stream_events(
            STEP_PROMPTS[step], deps=deps, message_history=history, model=model(model_id),
            model_settings=model_settings(model_id), usage_limits=usage_limits(),
        ) as stream:
            async for ev in stream:
                if not verbose:
                    pass
                elif isinstance(ev, FunctionToolCallEvent):
                    print(f"  → {ev.part.tool_name}({ev.part.args_as_json_str()[:160]})", flush=True)
                elif isinstance(ev, FunctionToolResultEvent):
                    content = getattr(ev.part, "content", "")
                    print(f"    ← {str(content)[:200]}", flush=True)
                elif isinstance(ev, PartStartEvent) and isinstance(ev.part, TextPart):
                    print(ev.part.content, end="", flush=True)  # a text part's first chunk arrives here
                elif isinstance(ev, PartDeltaEvent) and isinstance(ev.delta, TextPartDelta):
                    print(ev.delta.content_delta, end="", flush=True)
                if hasattr(ev, "result"):
                    result = ev.result
        if result is None:
            raise RuntimeError(f"step {step} produced no result")
        history = list(result.all_messages())
        # Tool validation retries: a ModelRetry raised by a tool comes back to the model as a tool return with
        # outcome "retried" (older Pydantic AI: a RetryPromptPart, still used for argument validation errors).
        for m in result.new_messages():
            for part in getattr(m, "parts", []):
                if isinstance(part, RetryPromptPart) or getattr(part, "outcome", None) == "retried":
                    totals["tool_retries"] += 1
                    name = part.tool_name or "(output)"
                    totals["retries_by_tool"][name] = totals["retries_by_tool"].get(name, 0) + 1
        u = result.usage
        for k in ("input_tokens", "output_tokens", "cache_read_tokens", "requests"):
            totals[k] += getattr(u, k) or 0
        totals["seconds"] += time.monotonic() - t0
        # OpenRouter reports the billed cost on each response; direct Anthropic runs do not.
        costs = [m.provider_details["cost"] for m in result.new_messages()
                 if isinstance(m, ModelResponse) and (m.provider_details or {}).get("cost") is not None]
        if costs:
            totals["cost_usd"] = round((totals["cost_usd"] or 0) + sum(costs), 4)
        cases.finish_run(run_id, json.loads(result.new_messages_json()), "done", None,
                         {k: getattr(u, k) for k in ("input_tokens", "output_tokens", "cache_read_tokens", "requests")})
        totals["steps_done"].append(step)
        if step == "phenotype":
            n = _confirm_proposed(case_id)
            if verbose:
                print(f"\n  [simulated doctor] confirmed {n} proposed HPO terms")
    return totals


def main() -> None:
    ap = argparse.ArgumentParser(prog="genedoc")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    r = sub.add_parser("run")
    r.add_argument("case_id")
    r.add_argument("--steps", nargs="+", default=["phenotype", "analyse", "report"], choices=list(STEP_PROMPTS))
    r.add_argument("--quiet", action="store_true")
    s = sub.add_parser("score")
    s.add_argument("case_id")
    i = sub.add_parser("import-public")
    i.add_argument("case_json", type=Path, help="a backend/demo/cases/*.case.json file")
    e = sub.add_parser("eval", help="run the public corpus on one or more models and compare them")
    e.add_argument("--models", nargs="+", required=True,
                   help="GENEDOC_MODEL values, e.g. openrouter:anthropic/claude-haiku-5.5; 'baseline:phenotype' for "
                        "the phenotype-only ranking with the published HPO terms")
    e.add_argument("--cases", nargs="+", help="corpus case ids (file stems in demo/cases), default all")
    ho = e.add_mutually_exclusive_group()
    ho.add_argument("--held-out", dest="held_out", action="store_true", default=None, help="only the 2026 cases")
    ho.add_argument("--no-held-out", dest="held_out", action="store_false", help="only cases published before 2026")
    e.add_argument("--repeats", type=int, default=1, help="runs per case and model, for run-to-run variance")
    e.add_argument("--steps", nargs="+", default=["phenotype", "analyse", "report"], choices=list(STEP_PROMPTS))
    e.add_argument("--out", type=Path, help="batch directory (default data/eval/<timestamp>); reuse it to resume")
    e.add_argument("--jobs", type=int, default=1, help="runs in parallel (the public APIs are rate limited)")
    e.add_argument("--retry-errors", action="store_true", help="on resume, rerun runs that failed")
    e.add_argument("--attempts", type=int, default=2, help="tries per run on rate limits and API outages")
    e.add_argument("--db", default="eval.sqlite", help="SQLite file in the data dir for the evaluation cases")
    e.add_argument("--verbose", action="store_true", help="stream tool calls and text (best with --jobs 1)")
    er = sub.add_parser("eval-report", help="rebuild the comparison table from one or more batch directories")
    er.add_argument("dirs", nargs="+", type=Path)
    er.add_argument("--out", type=Path, help="write the Markdown here instead of printing it")
    args = ap.parse_args()

    if args.cmd == "eval-report":
        from .evaluation import report_from_dirs
        md = report_from_dirs(args.dirs)
        if args.out:
            args.out.write_text(md)
            print(f"wrote {args.out}")
        else:
            print(md)
        return
    if args.cmd == "eval":
        _eval(args)
        return

    db.init_db()
    from .main import seed_demo
    seed_demo()
    if args.cmd == "list":
        for c in cases.list_cases():
            truth = (cases.get_case(c["id"]) or {}).get("ground_truth") or {}
            flags = " ".join(f for f in (truth.get("difficulty"), "held-out" if truth.get("held_out") else None) if f)
            print(f"{c['id']}  {c['n_variants']:>4} var  {c['n_hpo']:>3} hpo  {c['source']:<52} {flags:<14} {c['title'][:50]}")
    elif args.cmd == "run":
        totals = asyncio.run(run_case(args.case_id, args.steps, verbose=not args.quiet))
        print("\n=== usage ===\n" + json.dumps(totals, indent=2))
        print("=== score ===\n" + json.dumps(score_case(args.case_id), indent=2, ensure_ascii=False))
    elif args.cmd == "score":
        print(json.dumps(score_case(args.case_id), indent=2, ensure_ascii=False))
    elif args.cmd == "import-public":
        from .main import seed_public_case
        c = seed_public_case(args.case_json)
        print(c["id"] if c else "already imported")


def _eval(args: argparse.Namespace) -> None:
    from . import evaluation as ev
    from .services.hpo import get_index

    os.environ.setdefault("PYDANTIC_AI_NO_BANNER", "1")
    settings.db_name = args.db  # evaluation cases stay out of the UI's database
    db.init_db()
    try:
        get_index()
    except RuntimeError as e:
        raise SystemExit(str(e))
    files = ev.corpus_files(args.cases, args.held_out)
    if not files:
        raise SystemExit("no cases selected")
    out = args.out or ev.default_out_dir()
    print(f"batch {out}: {len(files)} cases x {len(args.models)} models x {args.repeats} repeats "
          f"(git {ev.git_commit()}, prompt {ev.prompt_version()}, database {settings.db_path})", flush=True)
    batch = ev.Batch(out_dir=out, models=args.models, case_files=files, repeats=args.repeats, steps=args.steps,
                     jobs=args.jobs, retry_errors=args.retry_errors, verbose=args.verbose, attempts=args.attempts)
    try:
        asyncio.run(ev.run_batch(batch))
    except KeyboardInterrupt:
        print(f"\ninterrupted; finished runs are in {out / 'results.jsonl'}. Resume with the same command and "
              f"--out {out}")
        raise SystemExit(130)
    print(f"\nresults: {out / 'results.jsonl'}\nreport:  {out / 'report.md'}\n")
    print((out / "report.md").read_text())


if __name__ == "__main__":
    main()
