"""FastAPI app: REST for case data, AG-UI for the agent (consumed by CopilotKit in the frontend)."""

from __future__ import annotations

import asyncio
import json
import logging
import shutil
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse, Response
from pydantic import BaseModel
from pydantic_ai import AgentRunResult
from pydantic_ai.ui.ag_ui import AGUIAdapter

from . import cases, db
from .agent.agent import agent, model, model_settings, usage_limits
from .agent.state import build_state, snapshot_event
from .agent.tools import Deps
from .config import settings
from .services import phenopacket
from .services.hpo import get_index

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("genedoc")

DEMO_DIR = Path(__file__).resolve().parent.parent / "demo"


def _seed_vcf(case_id: str, src: Path, name: str) -> None:
    dest = settings.uploads_dir / case_id / name
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(src, dest)
    cases.import_vcf(case_id, dest)


def seed_demo() -> None:
    """Create the bundled cases once: the synthetic CF demo and the public Phenopacket Store cases."""
    existing = {c["source"] for c in cases.list_cases()}
    if "demo" not in existing:
        meta = json.loads((DEMO_DIR / "demo_case.json").read_text())
        case = cases.create_case(meta["title"], meta["clinical_text"], meta.get("sex"), meta.get("age"),
                                 meta.get("family_history", ""), "demo", meta.get("ground_truth"))
        _seed_vcf(case["id"], DEMO_DIR / "demo.vcf", "demo.vcf")
        log.info("Seeded demo case %s", case["id"])
    for meta_path in sorted((DEMO_DIR / "cases").glob("*.case.json")):
        case = seed_public_case(meta_path, existing)
        if case:
            log.info("Seeded public case %s (%s)", case["id"], case["source"])


def seed_public_case(meta_path: Path, existing: set[str] | None = None) -> dict[str, Any] | None:
    """A public case: German letter written from a phenopacket, causal variant spiked into decoys.
    HPO terms are NOT imported (the agent has to extract them from the letter); they stay in the
    ground truth for scoring phenotype extraction."""
    meta = json.loads(meta_path.read_text())
    pp = phenopacket.load(meta_path.parent / meta["phenopacket"])
    source = f"phenopacket:{pp['id']}"
    if existing is not None and source in existing:
        return None
    truth = {**pp["ground_truth"], "hpo_terms": pp["hpo_terms"], "references": pp["references"],
             "held_out": bool(meta.get("held_out")), "difficulty": meta.get("difficulty")}
    case = cases.create_case(meta["title"], meta["clinical_text"], pp["sex"], pp["age"],
                             meta.get("family_history", ""), source, truth)
    vcf = phenopacket.spike_vcf((meta_path.parent / meta["background"]).resolve(), pp["ground_truth"]["variants"],
                                settings.uploads_dir / case["id"] / "case.vcf")
    cases.import_vcf(case["id"], vcf)
    return case


@asynccontextmanager
async def lifespan(_: FastAPI):
    db.init_db()
    seed_demo()
    try:
        await asyncio.to_thread(get_index)  # load HPO once at startup
    except RuntimeError as e:
        log.warning("%s", e)
    yield


app = FastAPI(title="GeneDoc", version="0.1.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

def _case_or_404(case_id: str) -> dict[str, Any]:
    c = cases.get_case(case_id)
    if not c:
        raise HTTPException(404, "case not found")
    c.pop("ground_truth", None)  # benchmark answers stay server-side
    return c


# ---------------- models ----------------

class CaseIn(BaseModel):
    title: str
    clinical_text: str = ""
    sex: str | None = None
    age: str | None = None
    family_history: str = ""


class CasePatch(BaseModel):
    title: str | None = None
    clinical_text: str | None = None
    sex: str | None = None
    age: str | None = None
    family_history: str | None = None
    status: str | None = None


class HpoIn(BaseModel):
    hpo_id: str
    status: Literal["proposed", "confirmed", "excluded"] = "confirmed"
    # None keeps the term's current flag, so confirming a negated finding does not turn it into a present one.
    excluded: bool | None = None


class ReviewIn(BaseModel):
    status: Literal["accepted", "rejected", "pending"]
    note: str | None = None


class Section(BaseModel):
    key: str
    title: str
    content: str


class ReportIn(BaseModel):
    sections: list[Section]


# ---------------- routes ----------------

@app.get("/api/health")
def health() -> dict[str, Any]:
    try:
        n_terms = len(get_index().terms)
    except RuntimeError:
        n_terms = 0
    return {"ok": True, "model": settings.model, "hpo_terms_loaded": n_terms}


@app.get("/api/cases")
def list_cases() -> list[dict[str, Any]]:
    return cases.list_cases()


@app.post("/api/cases")
def create_case(body: CaseIn) -> dict[str, Any]:
    c = cases.create_case(body.title, body.clinical_text, body.sex, body.age, body.family_history)
    c.pop("ground_truth", None)
    return c


@app.get("/api/cases/{case_id}")
def get_case(case_id: str) -> dict[str, Any]:
    return _case_or_404(case_id)


@app.patch("/api/cases/{case_id}")
def patch_case(case_id: str, body: CasePatch) -> dict[str, Any]:
    _case_or_404(case_id)
    cases.update_case(case_id, **body.model_dump(exclude_none=True))
    db.audit(case_id, "doctor", "case_edited", body.model_dump(exclude_none=True))
    return _case_or_404(case_id)


@app.delete("/api/cases/{case_id}")
def delete_case(case_id: str) -> dict[str, bool]:
    cases.delete_case(case_id)
    return {"ok": True}


@app.post("/api/cases/{case_id}/vcf")
async def upload_vcf(case_id: str, file: UploadFile = File(...)) -> dict[str, Any]:
    _case_or_404(case_id)
    name = Path(file.filename or "upload.vcf").name
    if not (name.endswith(".vcf") or name.endswith(".vcf.gz")):
        raise HTTPException(400, "expected a .vcf or .vcf.gz file")
    dest = settings.uploads_dir / case_id / name
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(await file.read())
    n = cases.import_vcf(case_id, dest)
    return {"variants": n}


@app.post("/api/cases/import/phenopacket")
async def import_phenopacket(file: UploadFile = File(...)) -> dict[str, Any]:
    """Create a test case from a phenopacket. HPO terms are imported as confirmed; the causal variant is
    stored as ground truth and spiked into the demo background VCF."""
    try:
        pp = phenopacket.parse_phenopacket(json.loads(await file.read()))
    except (json.JSONDecodeError, AttributeError) as e:
        raise HTTPException(400, f"not a phenopacket JSON: {e}") from e
    case = cases.create_case(pp["id"] or "Phenopacket case", "", pp["sex"], pp["age"], "",
                             f"phenopacket:{pp['id']}", pp["ground_truth"])
    idx = get_index()
    for t in pp["hpo_terms"]:
        term = idx.get(t["hpo_id"])
        if term:
            cases.upsert_hpo(case["id"], term.id, term.label, "confirmed", "import", None, term.label_de, t["excluded"])
    vcf = phenopacket.spike_vcf(DEMO_DIR / "background.vcf", pp["ground_truth"]["variants"],
                                settings.uploads_dir / case["id"] / "spiked.vcf")
    cases.import_vcf(case["id"], vcf)
    return _case_or_404(case["id"])


@app.get("/api/hpo/search")
def hpo_search(q: str, limit: int = 15) -> list[dict[str, Any]]:
    return [{"hpo_id": t.id, "label": t.label, "label_de": t.label_de, "definition": t.definition}
            for t in get_index().search(q, limit)]


@app.get("/api/cases/{case_id}/hpo")
def list_hpo(case_id: str) -> list[dict[str, Any]]:
    return cases.list_hpo(case_id)


@app.put("/api/cases/{case_id}/hpo")
def put_hpo(case_id: str, body: HpoIn) -> list[dict[str, Any]]:
    _case_or_404(case_id)
    term = get_index().get(body.hpo_id)
    if not term:
        raise HTTPException(400, "unknown HPO ID")
    existing = {t["hpo_id"]: t for t in cases.list_hpo(case_id)}.get(term.id, {})
    excluded = bool(existing.get("excluded")) if body.excluded is None else body.excluded
    cases.upsert_hpo(case_id, term.id, term.label, body.status, "doctor", existing.get("evidence"), term.label_de,
                     excluded)
    db.audit(case_id, "doctor", "hpo_set", {**body.model_dump(), "excluded": excluded})
    return cases.list_hpo(case_id)


@app.delete("/api/cases/{case_id}/hpo/{hpo_id}")
def delete_hpo(case_id: str, hpo_id: str) -> list[dict[str, Any]]:
    cases.delete_hpo(case_id, hpo_id)
    db.audit(case_id, "doctor", "hpo_removed", {"hpo_id": hpo_id})
    return cases.list_hpo(case_id)


@app.get("/api/cases/{case_id}/variants")
def list_variants(case_id: str) -> list[dict[str, Any]]:
    """Variants with `phenotype_score`: how well the gene's known disease phenotypes match the confirmed HPO terms
    (the same ranking filter_variants uses; 0 without confirmed terms)."""
    variants = cases.list_variants(case_id)
    hpo = cases.confirmed_hpo_ids(case_id)
    genes = sorted({g for v in variants if (g := (v.get("annotation") or {}).get("gene") or v.get("gene"))})
    scores: dict[str, float] = {}
    if hpo and genes:
        try:
            scores = {g["gene"]: g["score"] for g in get_index().rank_genes(hpo, genes, limit=len(genes))}
        except RuntimeError:  # HPO reference files missing
            pass
    for v in variants:
        v["phenotype_score"] = scores.get((v.get("annotation") or {}).get("gene") or v.get("gene") or "", 0.0)
    return variants


@app.get("/api/cases/{case_id}/candidates")
def list_candidates(case_id: str) -> list[dict[str, Any]]:
    return cases.list_candidates(case_id)


@app.post("/api/cases/{case_id}/candidates/{cand_id}/review")
def review_candidate(case_id: str, cand_id: str, body: ReviewIn) -> list[dict[str, Any]]:
    cases.review_candidate(case_id, cand_id, body.status, body.note)
    return cases.list_candidates(case_id)


@app.get("/api/cases/{case_id}/report")
def get_report(case_id: str) -> dict[str, Any]:
    return cases.get_report(case_id)


@app.put("/api/cases/{case_id}/report")
def put_report(case_id: str, body: ReportIn) -> dict[str, Any]:
    cases.save_report(case_id, [s.model_dump() for s in body.sections], "doctor")
    return cases.get_report(case_id)


@app.get("/api/cases/{case_id}/report.md", response_class=PlainTextResponse)
def export_report(case_id: str) -> str:
    case = _case_or_404(case_id)
    rep = cases.get_report(case_id)
    parts = [f"# Humangenetischer Befundbericht (ENTWURF)\n\n_{case['title']}_ · Forschungsprototyp, nicht für die Patientenversorgung\n"]
    parts += [f"## {s['title']}\n\n{s['content'].strip()}\n" for s in rep["sections"] if s["content"].strip()]
    return "\n".join(parts)


@app.get("/api/cases/{case_id}/state")
def get_state(case_id: str) -> dict[str, Any]:
    """The shared agent state, for the UI to load before the first run and after doctor edits."""
    _case_or_404(case_id)
    return build_state(case_id).model_dump(mode="json")


@app.get("/api/cases/{case_id}/runs")
def list_runs(case_id: str) -> list[dict[str, Any]]:
    return cases.list_runs(case_id)


@app.post("/api/agent/{case_id}")
async def agent_endpoint(case_id: str, request: Request) -> Response:
    """AG-UI endpoint. CopilotKit's HttpAgent posts RunAgentInput here and receives an SSE event stream:
    text and reasoning deltas, tool calls and results, and STATE_SNAPSHOT events with the case state."""
    _case_or_404(case_id)
    run_id = cases.create_run(case_id, "agui", "", settings.model)

    async def on_complete(result: AgentRunResult[Any]):
        u = result.usage
        cases.finish_run(run_id, json.loads(result.all_messages_json()), "done",
                         None, {"input_tokens": u.input_tokens, "output_tokens": u.output_tokens,
                                "cache_read_tokens": u.cache_read_tokens, "requests": u.requests})
        yield snapshot_event(case_id)

    return await AGUIAdapter.dispatch_request(
        request,
        agent=agent,
        deps=Deps(case_id=case_id),
        model=model(),
        model_settings=model_settings(),
        usage_limits=usage_limits(),
        on_complete=on_complete,
    )
