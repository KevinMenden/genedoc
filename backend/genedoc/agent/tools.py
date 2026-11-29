"""Genetics tools for the Pydantic AI agent.

Design rules
- Facts come from tools, never from the model: every database value and citation is fetched here.
- The agent writes state only through validated tools (HPO proposals, candidates, report). Invalid
  input raises ModelRetry with a message the agent can act on, instead of silently storing it.
- The ACMG class is computed by services/acmg.py from the proposed codes.
- Ground truth of benchmark cases is never exposed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, Field
from pydantic_ai import FunctionToolset, ModelRetry, RunContext, ToolReturn

from .. import cases
from ..services import acmg, gnomad, ncbi, vep
from ..services import vcf as vcf_svc
from ..services.hpo import get_index
from .state import CaseState, snapshot_event

IMPACT_RANK = {"HIGH": 0, "MODERATE": 1, "LOW": 2, "MODIFIER": 3}


@dataclass
class Deps:
    """Per-run dependencies handed to every tool.

    `state` makes this an AG-UI StateHandler: the adapter fills it with the client's state at the start of a
    run. Tools read case data from the database, not from it, and push fresh snapshots back with `_updated`.
    """

    case_id: str
    state: CaseState = field(default_factory=CaseState)
    fetched_pmids: set[str] = field(default_factory=set)


def _updated(deps: Deps, value: Any) -> ToolReturn:
    """Return a tool result and push the case's new state to the UI."""
    return ToolReturn(return_value=value, metadata=[snapshot_event(deps.case_id)])


def _known_pmids(deps: Deps) -> set[str]:
    known = set(deps.fetched_pmids)
    for c in cases.list_candidates(deps.case_id):
        for e in c["data"].get("acmg_evidence", []):
            known.update(str(p) for p in e.get("pmids", []))
    return known


# ---------------- input models ----------------

class HpoProposal(BaseModel):
    hpo_id: str = Field(description="HP:0000000 ID found with hpo_search")
    evidence: str = Field(description="Exact quote from the clinical text that supports the term")
    excluded: bool = Field(False, description="True if the finding is explicitly reported as absent")


class EvidenceItem(BaseModel):
    code: str = Field(description="ACMG code with optional strength, e.g. PVS1, PS3_Moderate, PM2_Supporting")
    rationale: str
    pmids: list[str] = Field(default_factory=list, description="PMIDs read with pubmed_fetch")
    sources: list[str] = Field(default_factory=list, description="URLs or database records (ClinVar, gnomAD)")


class CandidateIn(BaseModel):
    variant_id: str = Field(description="chrom-pos-ref-alt as returned by filter_variants")
    gene: str
    hgvsc: str | None = None
    hgvsp: str | None = None
    zygosity: str | None = None
    disease: str | None = Field(None, description="Best-fitting disease with OMIM/ORPHA ID")
    inheritance: str | None = Field(None, description="AD, AR, XLR, XLD, mito, ...")
    inheritance_fit: str | None = Field(None, description="Does zygosity / segregation fit the mode of inheritance?")
    phenotype_fit: str | None = Field(None, description="Which patient features fit, which do not")
    acmg_evidence: list[EvidenceItem]
    summary: str = Field(description="Two to four sentences for the doctor, in German")
    open_questions: list[str] = Field(default_factory=list)


class ReportSectionIn(BaseModel):
    key: Literal["indikation", "klinik", "methode", "befund", "beurteilung", "empfehlung"]
    content: str


# ---------------- tools ----------------

toolset: FunctionToolset[Deps] = FunctionToolset()


@toolset.tool
async def get_case(ctx: RunContext[Deps]) -> dict[str, Any]:
    """Get the current case: clinical text (often German), sex, age, family history, HPO terms with their
    status, saved candidates with the doctor's review, and variant counts."""
    cid = ctx.deps.case_id
    case = cases.get_case(cid)
    if not case:
        raise ModelRetry("Case not found")
    variants = cases.list_variants(cid)
    return {
        "title": case["title"],
        "clinical_text": case["clinical_text"],
        "sex": case["sex"],
        "age": case["age"],
        "family_history": case["family_history"],
        "hpo_terms": [{k: t[k] for k in ("hpo_id", "label", "status", "excluded", "evidence")} for t in cases.list_hpo(cid)],
        "candidates": [
            {k: c[k] for k in ("rank", "gene", "variant_id", "acmg_class", "doctor_status", "doctor_note")}
            for c in cases.list_candidates(cid)
        ],
        "n_variants": len(variants),
        "n_annotated": sum(1 for v in variants if v.get("annotation")),
        "genome_build": "GRCh38",
    }


@toolset.tool_plain
async def hpo_search(query: str, limit: int = 8) -> list[dict[str, Any]]:
    """Search the Human Phenotype Ontology by English or German text, or look up an HP: ID.

    Args:
        query: Free text such as 'Krampfanfall' or 'short stature', or an ID like HP:0001250.
        limit: Maximum number of hits.
    """
    return [{"hpo_id": t.id, "label": t.label, "label_de": t.label_de, "definition": t.definition[:240]}
            for t in get_index().search(query, limit)]


@toolset.tool
async def propose_hpo_terms(ctx: RunContext[Deps], terms: list[HpoProposal]) -> ToolReturn:
    """Propose HPO terms for the case. The doctor confirms or rejects each one in the UI.
    Terms the doctor already confirmed or excluded are left unchanged."""
    idx = get_index()
    cid = ctx.deps.case_id
    existing = {t["hpo_id"]: t for t in cases.list_hpo(cid)}
    added, rejected = [], []
    for t in terms:
        term = idx.get(t.hpo_id)
        if not term:
            rejected.append({"hpo_id": t.hpo_id, "reason": "unknown HPO ID; use hpo_search"})
            continue
        if existing.get(term.id, {}).get("status") in ("confirmed", "excluded"):
            continue
        cases.upsert_hpo(cid, term.id, term.label, "proposed", "agent", t.evidence, term.label_de, t.excluded)
        added.append({"hpo_id": term.id, "label": term.label})
    return _updated(ctx.deps, {"proposed": added, "rejected": rejected,
            "note": "Ask the doctor to confirm the proposed terms before running the analysis."})


@toolset.tool
async def annotate_variants(ctx: RunContext[Deps]) -> ToolReturn:
    """Annotate all not-yet-annotated case variants with Ensembl VEP (consequence, HGVS, REVEL, AlphaMissense,
    SpliceAI, CADD), and with gnomAD v4 frequency for coding and splice variants. Call once before filtering;
    safe to call again."""
    cid = ctx.deps.case_id
    variants = [v for v in cases.list_variants(cid) if not v.get("annotation")]
    if len(variants) > 5000:
        raise ModelRetry(f"{len(variants)} variants is too many for the public VEP API; ask the doctor to "
                         "pre-filter the VCF or use the Exomiser pipeline (MVP 2).")
    if variants:
        objs = [vcf_svc.VcfVariant(v["chrom"], v["pos"], v["ref"], v["alt"], v["qual"], v["filter"],
                                   v["genotype"], v["zygosity"]) for v in variants]
        anns = await vep.annotate([vcf_svc.to_vep_input(o) for o in objs])
        for v, ann in zip(variants, anns):
            if IMPACT_RANK.get(ann.get("impact", "MODIFIER"), 3) <= 1 or "splice" in (ann.get("consequence") or ""):
                try:
                    ann["gnomad"] = await gnomad.variant_frequency(v["variant_id"])
                except Exception as e:  # noqa: BLE001 - keep annotating the other variants
                    ann["gnomad"] = {"error": str(e)[:200]}
            cases.set_variant_annotation(cid, v["variant_id"], ann)
    by_impact: dict[str, int] = {}
    allv = cases.list_variants(cid)
    for v in allv:
        imp = (v.get("annotation") or {}).get("impact", "unannotated")
        by_impact[imp] = by_impact.get(imp, 0) + 1
    return _updated(ctx.deps, {"annotated_now": len(variants), "total": len(allv), "by_impact": by_impact})


@toolset.tool
async def filter_variants(
    ctx: RunContext[Deps],
    max_af: float = 0.01,
    min_impact: Literal["HIGH", "MODERATE", "LOW", "MODIFIER"] = "MODERATE",
    include_splice_region: bool = True,
    genes: list[str] | None = None,
    limit: int = 40,
) -> dict[str, Any]:
    """List annotated variants passing the filters, sorted by the gene's phenotype similarity to the confirmed
    HPO terms, then by impact.

    Args:
        max_af: Maximum gnomAD allele frequency (variants absent from gnomAD always pass).
        min_impact: Lowest VEP impact to keep.
        include_splice_region: Keep splice-region variants regardless of impact.
        genes: Restrict to these gene symbols.
        limit: Maximum rows returned.
    """
    cid = ctx.deps.case_id
    min_rank = IMPACT_RANK[min_impact]
    gene_set = set(genes or [])
    rows = []
    for v in cases.list_variants(cid):
        a = v.get("annotation") or {}
        if not a or a.get("error"):
            continue
        gene = a.get("gene") or v.get("gene")
        if gene_set and gene not in gene_set:
            continue
        splice = "splice" in (a.get("consequence") or "")
        if IMPACT_RANK.get(a.get("impact", "MODIFIER"), 3) > min_rank and not (include_splice_region and splice):
            continue
        af = (a.get("gnomad") or {}).get("af")
        if af is not None and af > max_af:
            continue
        rows.append({"variant_id": v["variant_id"], "gene": gene, "zygosity": v["zygosity"],
                     "hgvsc": a.get("hgvsc"), "hgvsp": a.get("hgvsp"), "consequence": a.get("consequence"),
                     "impact": a.get("impact"), "gnomad_af": af,
                     "gnomad_hom": (a.get("gnomad") or {}).get("homozygotes"),
                     "revel": a.get("revel"), "alphamissense": a.get("alphamissense"),
                     "spliceai": a.get("spliceai"), "cadd_phred": a.get("cadd_phred"),
                     "ensembl_clin_sig": a.get("ensembl_clin_sig")})
    hpo = cases.confirmed_hpo_ids(cid)
    scores: dict[str, float] = {}
    if hpo:
        pool = sorted({r["gene"] for r in rows if r["gene"]})
        scores = {g["gene"]: g["score"] for g in get_index().rank_genes(hpo, pool, limit=len(pool) or 1)}
    for r in rows:
        r["phenotype_score"] = scores.get(r["gene"], 0.0)
    rows.sort(key=lambda r: (-r["phenotype_score"], IMPACT_RANK.get(r["impact"] or "MODIFIER", 3)))
    return {"n_passing": len(rows), "variants": rows[:limit], "confirmed_hpo_terms": len(hpo)}


@toolset.tool
async def rank_genes_by_phenotype(ctx: RunContext[Deps], genes: list[str] | None = None, limit: int = 20) -> list[dict[str, Any]]:
    """Rank genes by semantic similarity (Resnik, HPO annotations) between their known disease phenotypes and
    the case's confirmed HPO terms.

    Args:
        genes: Restrict to these gene symbols; omit to rank all genes with HPO annotations.
        limit: Maximum number of genes.
    """
    hpo = cases.confirmed_hpo_ids(ctx.deps.case_id)
    if not hpo:
        raise ModelRetry("No confirmed HPO terms yet. Propose terms and ask the doctor to confirm them.")
    return get_index().rank_genes(hpo, genes, limit)


@toolset.tool
async def gene_disease_profile(ctx: RunContext[Deps], gene: str) -> list[dict[str, Any]]:
    """Diseases linked to a gene (OMIM/Orphanet via HPO annotations), with which of the patient's confirmed HPO
    terms each disease explains and which it does not."""
    return get_index().gene_disease_profile(gene, cases.confirmed_hpo_ids(ctx.deps.case_id))


@toolset.tool_plain
async def gnomad_variant(variant_id: str) -> dict[str, Any]:
    """gnomAD v4 allele frequency, homozygote count and FAF95 popmax for a GRCh38 variant.

    Args:
        variant_id: chrom-pos-ref-alt, e.g. 7-117559590-ATCT-A.
    """
    return await gnomad.variant_frequency(variant_id)


@toolset.tool_plain
async def gnomad_gene_constraint(gene: str) -> dict[str, Any]:
    """gnomAD gene constraint: pLI, LOEUF (oe_lof_upper) and missense Z, for PVS1 and PP2 reasoning."""
    return await gnomad.gene_constraint(gene)


@toolset.tool_plain
async def clinvar_search(query: str, limit: int = 10) -> list[dict[str, Any]]:
    """Search ClinVar. Returns classification, review status, conditions and the ClinVar URL.

    Args:
        query: rsID, HGVS (e.g. NM_000492.4:c.1521_1523del) or gene ('CFTR[gene]').
        limit: Maximum records.
    """
    return await ncbi.clinvar_lookup(query, limit)


@toolset.tool_plain
async def pubmed_search(query: str, limit: int = 10) -> list[dict[str, Any]]:
    """Search PubMed. Returns PMIDs, titles, journal and year, without abstracts. Read abstracts with
    pubmed_fetch before citing anything."""
    return await ncbi.pubmed_search(query, limit)


@toolset.tool
async def pubmed_fetch(ctx: RunContext[Deps], pmids: list[str]) -> list[dict[str, Any]]:
    """Fetch titles and abstracts for up to 10 PMIDs. Only PMIDs fetched here can be cited in candidates or
    the report."""
    recs = await ncbi.pubmed_fetch([str(p) for p in pmids][:10])
    ctx.deps.fetched_pmids.update(r["pmid"] for r in recs if r.get("pmid"))
    return recs


@toolset.tool_plain
async def acmg_classify(codes: list[str]) -> dict[str, Any]:
    """Compute the ACMG/AMP class from evidence codes with the Bayesian points system (Tavtigian 2020).

    Args:
        codes: Codes with optional strength suffix, e.g. ['PVS1', 'PS3_Moderate', 'PM2_Supporting', 'PP3'].
    """
    try:
        return acmg.classify(codes).as_dict()
    except ValueError as e:
        raise ModelRetry(str(e)) from e


@toolset.tool
async def save_candidates(ctx: RunContext[Deps], candidates: list[CandidateIn]) -> ToolReturn:
    """Save the ranked candidate list, best first, at most 10. Replaces earlier candidates the doctor has not
    reviewed. The server computes each ACMG class from the codes. Every PMID must have been read with
    pubmed_fetch."""
    cid = ctx.deps.case_id
    if len(candidates) > 10:
        raise ModelRetry("Save at most 10 candidates.")
    known_variants = {v["variant_id"] for v in cases.list_variants(cid)}
    known_pmids = _known_pmids(ctx.deps)
    problems = []
    for c in candidates:
        if c.variant_id not in known_variants:
            problems.append(f"{c.variant_id}: not a variant of this case")
        for e in c.acmg_evidence:
            try:
                acmg.parse_code(e.code)
            except ValueError as ex:
                problems.append(str(ex))
            bad = [p for p in e.pmids if str(p) not in known_pmids]
            if bad:
                problems.append(f"{c.gene} {e.code}: PMIDs not fetched yet: {bad}. Fetch and read them first.")
    if problems:
        raise ModelRetry("Not saved. Fix these and call again:\n- " + "\n- ".join(problems))
    stored = cases.replace_candidates(cid, [c.model_dump() for c in candidates])
    return _updated(ctx.deps, {"saved": stored})


@toolset.tool
async def write_report(ctx: RunContext[Deps], sections: list[ReportSectionIn]) -> ToolReturn:
    """Write or update sections of the German draft report (Befundbericht). Use only confirmed HPO terms and
    saved candidates. Cite literature as [PMID:12345678]; only fetched PMIDs are accepted."""
    cid = ctx.deps.case_id
    report = cases.get_report(cid)
    by_key = {s["key"]: s for s in report["sections"]}
    cited = {p for s in sections for p in re.findall(r"PMID:\s?(\d+)", s.content)}
    bad = sorted(cited - _known_pmids(ctx.deps))
    if bad:
        raise ModelRetry(f"Not saved: cited PMIDs were not fetched: {bad}. Fetch them with pubmed_fetch or remove them.")
    for s in sections:
        by_key[s.key]["content"] = s.content
    cases.save_report(cid, report["sections"], "agent")
    return _updated(ctx.deps, {"saved_sections": [s.key for s in sections]})
