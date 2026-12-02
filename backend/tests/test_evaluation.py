"""Evaluation harness (M3), offline: scripted models stand in for real ones, VEP and gnomAD are mocked.

The scripted models replay what a model would do on a corpus case: `test:oracle` extracts exactly the
phenopacket's terms with the right polarity, `test:sloppy` takes every negated finding as present and needs one
tool retry. With them the scores have known values, so the harness's metrics, resume and report can be checked
without an API key. The live comparison runs on a machine with OPENROUTER_API_KEY (docs/RUNNING.md).
"""

import json

import pytest
import respx
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart, ToolCallPart, ToolReturnPart, UserPromptPart
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel

from conftest import needs_hpo
from corpus import CASE_FILES, genes_by_pos, load_meta, mock_gnomad_absent, mock_vep

CASES = ["PMID_25142838_P2", "PMID_17661815_Patient_B_III_3", "PMID_41757399_Case_Presentation"]  # easy, medium, held out


def _prompt(messages: list[ModelMessage]) -> str:
    for m in reversed(messages):
        for p in getattr(m, "parts", []):
            if isinstance(p, UserPromptPart) and isinstance(p.content, str):
                return p.content
    return ""


def _calls_this_turn(messages: list[ModelMessage]) -> set[str]:
    out = set()
    for m in reversed(messages):
        if any(isinstance(p, UserPromptPart) for p in getattr(m, "parts", [])):
            break
        out |= {p.tool_name for p in getattr(m, "parts", []) if isinstance(p, ToolCallPart)}
    return out


def _case_of(messages: list[ModelMessage]) -> dict:
    """The corpus case whose letter get_case returned."""
    text = next(p.content["clinical_text"] for m in messages for p in getattr(m, "parts", [])
                if isinstance(p, ToolReturnPart) and p.tool_name == "get_case")
    meta = next(m for m in (load_meta(f.name.removesuffix(".case.json")) for f in CASE_FILES)
                if m["clinical_text"] == text)
    pp = json.loads((CASE_FILES[0].parent / meta["phenopacket"]).read_text())
    return {"meta": meta, "features": pp["phenotypicFeatures"]}


def scripted(flip_excluded: bool = False, bad_code_first: bool = False, fail: Exception | None = None,
             fail_times: int = 1) -> FunctionModel:
    from genedoc.agent.fake_model import _analyse, _report, _turn_returns

    state = {"failures": 0}

    def script(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        if fail is not None and state["failures"] < fail_times:
            state["failures"] += 1
            raise fail
        prompt, calls = _prompt(messages), _calls_this_turn(messages)
        if prompt.startswith("Analysiere"):
            if bad_code_first and "acmg_classify" not in calls:
                return ModelResponse(parts=[ToolCallPart("acmg_classify", {"codes": ["XYZ9"]})])  # -> ModelRetry
            return _analyse(_turn_returns(messages))
        if prompt.startswith("Erstelle den Entwurf"):
            return _report(_turn_returns(messages))
        if "get_case" not in calls:
            return ModelResponse(parts=[ToolCallPart("get_case", {})])
        if "propose_hpo_terms" not in calls:
            c = _case_of(messages)
            terms = [{"hpo_id": f["type"]["id"], "evidence": c["meta"]["letter_terms"][f["type"]["id"]],
                      "excluded": bool(f.get("excluded")) and not flip_excluded} for f in c["features"]]
            return ModelResponse(parts=[ToolCallPart("propose_hpo_terms", {"terms": terms})])
        return ModelResponse(parts=[TextPart("Terme vorgeschlagen.")])

    async def stream(messages: list[ModelMessage], info: AgentInfo):
        for part in script(messages, info).parts:
            if isinstance(part, TextPart):
                yield part.content
            else:
                yield {0: DeltaToolCall(name=part.tool_name, json_args=json.dumps(part.args))}

    return FunctionModel(script, stream_function=stream, model_name="scripted")


@pytest.fixture
def offline(monkeypatch):
    """Scripted models by name, mocked VEP and gnomAD, no retry delay."""
    import genedoc.cli
    from genedoc import db, evaluation

    db.init_db()
    models: dict[str, FunctionModel] = {}
    monkeypatch.setattr(genedoc.cli, "model", lambda name=None: models[name])
    monkeypatch.setattr(evaluation, "RETRY_DELAY_S", 0)
    with respx.mock:
        respx.post(url__startswith="https://rest.ensembl.org/vep/").mock(
            side_effect=mock_vep(genes_by_pos([f.name.removesuffix(".case.json") for f in CASE_FILES])))
        respx.post("https://gnomad.broadinstitute.org/api").mock(side_effect=mock_gnomad_absent)
        yield models


def _by(records, model):
    return {r["case"]: r for r in records if r["model"] == model}


@needs_hpo
async def test_batch_scores_three_models(offline, tmp_path):
    from genedoc import evaluation as ev

    offline["test:oracle"] = scripted()
    offline["test:sloppy"] = scripted(flip_excluded=True, bad_code_first=True)
    out = tmp_path / "batch"
    records = await ev.run_batch(ev.Batch(out_dir=out, models=["test:oracle", "test:sloppy", ev.BASELINE],
                                          case_files=ev.corpus_files(CASES)))
    assert len(records) == 9 and all(r["status"] == "ok" for r in records), [r["error"] for r in records]
    lines = (out / "results.jsonl").read_text().splitlines()
    assert len(lines) == 9

    for case, r in _by(records, "test:oracle").items():
        s = r["score"]
        assert r["steps_done"] == ["phenotype", "analyse", "report"] and r["tool_retries"] == 0
        assert s["hpo_observed_recall"][0] == s["hpo_observed_recall"][1]
        assert s["hpo_observed_precision"][0] == s["hpo_observed_precision"][1]
        assert s["hpo_excluded_recall"][0] == s["hpo_excluded_recall"][1]
        assert s["hpo_polarity_errors"] == 0
        assert s["causal_gene_rank"] == 1 and s["top1"] and s["causal_variants"][0]["rank"] == 1
        assert s["expected_acmg_class"] == "Pathogenic" and s["acmg_agrees"] is True and s["acmg_plp_agrees"] is True
        assert s["report_sections_filled"] == 2 and s["report_sections_total"] == 6
        assert r["git_commit"] and len(r["prompt_version"]) == 12
        assert r["held_out"] == (case == "PMID_41757399_Case_Presentation")

    for case, r in _by(records, "test:sloppy").items():
        s = r["score"]
        n_excluded = s["hpo_excluded_recall"][1]
        assert s["hpo_excluded_recall"][0] == 0  # nothing negated
        assert 0 < s["hpo_polarity_errors"] <= n_excluded
        assert s["hpo_observed_precision"][0] < s["hpo_observed_precision"][1]
        assert r["tool_retries"] == 1 and r["retries_by_tool"] == {"acmg_classify": 1}

    for r in _by(records, ev.BASELINE).values():
        s = r["score"]
        assert s["causal_gene_rank"] == 1  # published observed terms rank the causal gene first (not hard cases)
        assert s["hpo_observed_recall"] is None and s["acmg_agrees"] is None and r["cost_usd"] is None

    man = json.loads((out / "manifest.json").read_text())
    assert man["models"] == ["test:oracle", "test:sloppy", ev.BASELINE] and man["cases"] == CASES
    assert man["prompt_version"] == ev.prompt_version() and len(man["corpus_version"]) == 12

    md = (out / "report.md").read_text()
    assert "| `test:oracle` | 3 | 0 | 3/3 (100%) |" in md
    assert "## Held-out cases" in md and "## Causal gene rank per case" in md
    assert "| PMID_41757399_Case_Presentation | WAS | easy | yes | 1 | " in md
    stats = ev.by_model(records)
    assert stats["test:oracle"]["hpo_recall"] == 1 and stats["test:oracle"]["polarity_errors"] == 0
    assert stats["test:sloppy"]["excl_recall"] == 0 and stats["test:sloppy"]["retries"] == 1
    assert stats["test:oracle"]["acmg_agree"] == (3, 3)


@needs_hpo
async def test_resume_skips_finished_runs_and_retries_failed_ones(offline, tmp_path):
    from pydantic_ai.exceptions import ModelHTTPError

    from genedoc import evaluation as ev

    out = tmp_path / "batch"
    files = ev.corpus_files(CASES[:1])

    # A model error that is not transient is recorded once, with what was done before it.
    offline["test:broken"] = scripted(fail=RuntimeError("tool call format not supported"), fail_times=99)
    # A rate limit on the first request: the run is retried on a fresh copy of the case and succeeds.
    offline["test:limited"] = scripted(fail=ModelHTTPError(429, "test:limited", {"error": "rate limited"}))
    b = ev.Batch(out_dir=out, models=["test:broken", "test:limited"], case_files=files, repeats=2)
    recs = await ev.run_batch(b)
    broken = [r for r in recs if r["model"] == "test:broken"]
    limited = sorted((r for r in recs if r["model"] == "test:limited"), key=lambda r: r["repeat"])
    assert [r["status"] for r in broken] == ["error", "error"]
    assert broken[0]["attempts"] == 1 and "tool call format" in broken[0]["error"] and broken[0]["steps_done"] == []
    assert [r["status"] for r in limited] == ["ok", "ok"]
    assert limited[0]["attempts"] == 2 and limited[1]["attempts"] == 1  # the scripted model fails only once
    assert "## Failed runs" in (out / "report.md").read_text()

    # Resume: nothing left to do, failed runs are kept.
    offline["test:broken"] = scripted()
    n = len((out / "results.jsonl").read_text().splitlines())
    await ev.run_batch(b)
    assert len((out / "results.jsonl").read_text().splitlines()) == n

    # With --retry-errors only the failed runs are run again, and replace their records.
    recs = await ev.run_batch(ev.Batch(out_dir=out, models=b.models, case_files=files, repeats=2, retry_errors=True))
    assert len((out / "results.jsonl").read_text().splitlines()) == n + 2
    assert len(recs) == 4 and all(r["status"] == "ok" for r in recs)
    assert ev.by_model(recs)["test:broken"]["failure_rate"] == 0
    assert "## Run-to-run variance" in (out / "report.md").read_text()


def _rec(model, case, repeat=1, rank=1, status="ok", cost=0.02, held_out=False, recall=(9, 10)):
    return {"key": f"{case}|{model}|{repeat}", "case": case, "model": model, "repeat": repeat, "status": status,
            "difficulty": "easy", "held_out": held_out, "seconds": 100.0, "cost_usd": cost, "tool_retries": 0,
            "input_tokens": 1000, "output_tokens": 100, "error": None if status == "ok" else "Boom: x",
            "steps_done": ["phenotype", "analyse", "report"] if status == "ok" else ["phenotype"],
            "git_commit": "abc", "prompt_version": "p1",
            "score": {"causal_gene_rank": rank, "true_genes": ["G"], "hpo_observed_recall": list(recall),
                      "hpo_observed_precision": [1, 2], "acmg_agrees": rank == 1, "acmg_plp_agrees": rank == 1,
                      "report_sections_filled": 6, "report_sections_total": 6}}


def test_aggregate_counts_failed_runs_as_misses():
    from genedoc import evaluation as ev

    recs = [_rec("a", "c1", rank=1), _rec("a", "c2", rank=4), _rec("a", "c3", rank=None, status="error", cost=None),
            _rec("a", "c4", rank=None, held_out=True)]
    a = ev.aggregate(recs)
    assert (a["runs"], a["failed"], a["top1"], a["top3"], a["top10"], a["not_found"]) == (4, 1, 1, 1, 2, 2)
    assert a["cost_total"] == pytest.approx(0.06) and a["cost_runs"] == 3 and a["cost_mean"] == pytest.approx(0.02)
    assert a["hpo_recall"] == pytest.approx(0.9) and a["hpo_precision"] == 0.5  # over runs that did the phenotype step
    assert a["acmg_agree"] == (1, 4)
    md = ev.report_markdown(recs)
    assert "| `a` | 4 | 1 | 1/4 (25%) | 1/4 (25%) | 2/4 (50%) | 2 |" in md
    assert "$0.060 (3 of 4 runs)" in md and "## Held-out cases" in md and "`c3|a|1` after phenotype: Boom: x" in md


def test_repeats_show_variance_and_mixed_versions():
    from genedoc import evaluation as ev

    recs = [_rec("a", "c1", 1, rank=1), _rec("a", "c1", 2, rank=3), _rec("a", "c2", 1, rank=1), _rec("a", "c2", 2, rank=1)]
    recs[1]["prompt_version"] = "p2"
    spread = ev.repeat_spread(recs)
    assert spread["a"]["top1"] == [1.0, 0.5] and spread["a"]["unstable_cases"] == ["c1"]
    md = ev.report_markdown(recs)
    assert "| c1 | G | easy |  | 1, 3 |" in md and "**Mixed versions:**" in md and "| `a` | 2 | 100%, 50% | 25 pp |" in md


def test_report_from_dirs_and_cli(tmp_path, monkeypatch, capsys):
    import sys

    from genedoc import cli

    for name, recs in {"b1": [_rec("a", "c1")], "b2": [_rec("b", "c1", rank=2)]}.items():
        (tmp_path / name).mkdir()
        (tmp_path / name / "results.jsonl").write_text("\n".join(json.dumps(r) for r in recs) + "\n")
    monkeypatch.setattr(sys, "argv", ["genedoc", "eval-report", str(tmp_path / "b1"), str(tmp_path / "b2")])
    cli.main()
    md = capsys.readouterr().out
    assert "| c1 | G | easy |  | 1 | 2 |" in md


def test_case_selection():
    from genedoc import evaluation as ev

    assert len(ev.corpus_files()) == len(CASE_FILES)
    held = ev.corpus_files(held_out=True)
    assert len(held) == 5 and all(load_meta(f.name.removesuffix(".case.json"))["held_out"] for f in held)
    assert len(ev.corpus_files(held_out=False)) == len(CASE_FILES) - 5
    with pytest.raises(SystemExit):
        ev.corpus_files(["nope"])
