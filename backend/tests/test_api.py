import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from pydantic_ai import ModelRetry

from conftest import needs_hpo

DEMO = Path(__file__).resolve().parents[1] / "demo"


@needs_hpo
def test_demo_case_flow():
    from genedoc.main import app
    with TestClient(app) as client:
        assert client.get("/api/health").json()["hpo_terms_loaded"] > 10000
        all_cases = client.get("/api/cases").json()
        demo = next(c for c in all_cases if c["source"] == "demo")
        assert demo["n_variants"] == 7
        cid = demo["id"]
        assert "ground_truth" not in client.get(f"/api/cases/{cid}").json()
        assert client.get("/api/hpo/search", params={"q": "steatorrhea"}).json()[0]["hpo_id"] == "HP:0002570"
        hpo = client.put(f"/api/cases/{cid}/hpo", json={"hpo_id": "HP:0002570"}).json()
        assert hpo[0]["status"] == "confirmed"
        rep = client.get(f"/api/cases/{cid}/report").json()
        rep["sections"][0]["content"] = "Verdacht auf Mukoviszidose."
        client.put(f"/api/cases/{cid}/report", json={"sections": rep["sections"]})
        assert "Mukoviszidose" in client.get(f"/api/cases/{cid}/report.md").text
        state = client.get(f"/api/cases/{cid}/state").json()
        assert state["variant_counts"]["total"] == 7 and state["hpo_terms"]


@needs_hpo
def test_agui_endpoint_with_fake_model(monkeypatch):
    """End-to-end AG-UI run with the scripted offline model: tool calls stream, state snapshots arrive."""
    from genedoc import config
    monkeypatch.setattr(config.settings, "model", "test", raising=False)
    from genedoc.main import app
    with TestClient(app) as client:
        cid = client.post("/api/cases", json={"title": "agui", "clinical_text": "Steatorrhoe, Gedeihstörung"}).json()["id"]
        body = {"threadId": "t1", "runId": "r1", "state": {}, "tools": [], "context": [], "forwardedProps": {},
                "messages": [{"id": "m1", "role": "user", "content": "Phänotyp erfassen"}]}
        with client.stream("POST", f"/api/agent/{cid}", json=body, headers={"Accept": "text/event-stream"}) as r:
            assert r.status_code == 200
            events = [json.loads(line[6:]) for line in r.iter_lines() if line.startswith("data: ")]
        types = [e["type"] for e in events]
        assert types[0] == "RUN_STARTED" and types[-1] == "RUN_FINISHED"
        assert "TOOL_CALL_START" in types and "TEXT_MESSAGE_CONTENT" in types
        snaps = [e for e in events if e["type"] == "STATE_SNAPSHOT"]
        terms = {t["hpo_id"]: t for t in snaps[-1]["snapshot"]["hpo_terms"]} if snaps else {}
        assert set(terms) == {"HP:0002570", "HP:0001508", "HP:0001250"} and terms["HP:0001250"]["excluded"]
        runs = client.get(f"/api/cases/{cid}/runs").json()
        assert runs[-1]["status"] == "done" and runs[-1]["events"]


@needs_hpo
async def test_tools_validate_outputs():
    """Agent tools reject unknown variants and unfetched PMIDs, and compute the ACMG class server-side."""
    from genedoc import cases as case_store, db
    from genedoc.agent.tools import CandidateIn, Deps, HpoProposal, ReportSectionIn, propose_hpo_terms, save_candidates, write_report
    db.init_db()
    c = case_store.create_case("t")
    case_store.import_vcf(c["id"], DEMO / "demo.vcf")
    ctx = SimpleNamespace(deps=Deps(case_id=c["id"]))

    res = await propose_hpo_terms(ctx, [HpoProposal(hpo_id="HP:0002570", evidence="Steatorrhoe"),
                                        HpoProposal(hpo_id="HP:9999999", evidence="x")])
    assert len(res.return_value["proposed"]) == 1 and len(res.return_value["rejected"]) == 1
    assert res.metadata[0].snapshot["hpo_terms"][0]["hpo_id"] == "HP:0002570"

    cand = CandidateIn.model_validate({
        "variant_id": "7-117559590-ATCT-A", "gene": "CFTR", "summary": "s",
        "acmg_evidence": [{"code": "PVS1", "rationale": "r"}, {"code": "PS3", "rationale": "r", "pmids": ["123"]}]})
    with pytest.raises(ModelRetry, match="PMIDs not fetched"):
        await save_candidates(ctx, [cand])

    ctx.deps.fetched_pmids.add("123")
    saved = (await save_candidates(ctx, [cand])).return_value["saved"][0]
    assert saved["acmg_class"] == "Pathogenic" and saved["acmg_points"] == 12

    with pytest.raises(ModelRetry):
        await write_report(ctx, [ReportSectionIn(key="befund", content="Siehe [PMID:999]")])


@needs_hpo
def test_doctor_edits_keep_flags_drafts_and_audit():
    """Confirming a negated finding keeps it negated; report edits are audited per section and the agent's
    draft stays restorable; variants carry the gene's phenotype score."""
    from genedoc import cases, db
    from genedoc.main import app
    with TestClient(app) as client:
        cid = client.post("/api/cases", json={"title": "edits", "clinical_text": "keine Krampfanfälle"}).json()["id"]
        cases.upsert_hpo(cid, "HP:0001250", "Seizure", "proposed", "agent", "keine Krampfanfälle", None, True)
        hpo = client.put(f"/api/cases/{cid}/hpo", json={"hpo_id": "HP:0001250", "status": "confirmed"}).json()
        assert hpo[0]["status"] == "confirmed" and hpo[0]["excluded"] == 1
        hpo = client.put(f"/api/cases/{cid}/hpo", json={"hpo_id": "HP:0001250", "excluded": False}).json()
        assert hpo[0]["excluded"] == 0  # an explicit flag still wins

        agent_sections = [{"key": "befund", "title": "Befund", "content": "Agent-Text"},
                          {"key": "beurteilung", "title": "Beurteilung", "content": "Agent-Beurteilung"}]
        cases.save_report(cid, agent_sections, "agent")
        edited = [{**agent_sections[0], "content": "Ärztin-Text"}, agent_sections[1]]
        rep = client.put(f"/api/cases/{cid}/report", json={"sections": edited}).json()
        assert rep["author"] == "doctor" and rep["sections"][0]["content"] == "Ärztin-Text"
        assert rep["agent_sections"][0]["content"] == "Agent-Text"  # restorable
        with db.tx() as c:
            last = c.execute("SELECT actor, payload FROM audit WHERE case_id=? AND action='report_saved' "
                             "ORDER BY id DESC LIMIT 1", (cid,)).fetchone()
        assert last["actor"] == "doctor" and json.loads(last["payload"]) == {"changed_sections": ["befund"]}

    with TestClient(app) as client:
        demo = next(c for c in client.get("/api/cases").json() if c["source"] == "demo")["id"]
        client.put(f"/api/cases/{demo}/hpo", json={"hpo_id": "HP:0002570"})  # steatorrhea
        vs = client.get(f"/api/cases/{demo}/variants").json()
        assert all("phenotype_score" in v for v in vs)
