"""Score a case against its ground truth (benchmark cases only)."""

from __future__ import annotations

from typing import Any

from . import cases
from .services.hpo import get_index


def _related(idx, a: str, b: str) -> bool:
    """Same term, or one is an ancestor of the other (a broader or narrower but correct term)."""
    return a == b or a in idx.ancestors(b) or b in idx.ancestors(a)


def score_case(case_id: str) -> dict[str, Any]:
    case = cases.get_case(case_id)
    if not case:
        raise ValueError("case not found")
    truth = case.get("ground_truth") or {}
    out: dict[str, Any] = {"case_id": case_id, "source": case["source"]}

    # Phenotype extraction: agent-proposed (or confirmed) terms vs the phenopacket's terms.
    idx = get_index()
    true_terms = [t for t in truth.get("hpo_terms", []) if idx.get(t["hpo_id"])]
    got = [t for t in cases.list_hpo(case_id) if t["source"] == "agent"]
    if true_terms:
        tp = [t for t in true_terms if not t["excluded"]]
        tn = [t for t in true_terms if t["excluded"]]
        gp = [t for t in got if not t["excluded"]]
        gn = [t for t in got if t["excluded"]]
        def recall(truth_list, got_list):
            hits = [t for t in truth_list if any(_related(idx, idx.resolve(t["hpo_id"]), g["hpo_id"]) for g in got_list)]
            return len(hits), len(truth_list)
        def precision(got_list, truth_list):
            hits = [g for g in got_list if any(_related(idx, g["hpo_id"], idx.resolve(t["hpo_id"])) for t in truth_list)]
            return len(hits), len(got_list)
        out["hpo_observed_recall"] = recall(tp, gp)
        out["hpo_observed_precision"] = precision(gp, tp)
        out["hpo_excluded_recall"] = recall(tn, gn)

    # Candidate ranking.
    true_genes = {v["gene"] for v in truth.get("variants", []) if v.get("gene")}
    true_vids = {f"{str(v['chrom']).removeprefix('chr')}-{v['pos']}-{v['ref']}-{v['alt']}"
                 for v in truth.get("variants", []) if v.get("chrom")} | {v["variant_id"] for v in truth.get("variants", []) if v.get("variant_id")}
    cands = cases.list_candidates(case_id)
    gene_rank = next((c["rank"] for c in cands if c["gene"] in true_genes), None)
    var_rank = next((c["rank"] for c in cands if c["variant_id"] in true_vids), None)
    out.update({
        "true_genes": sorted(true_genes),
        "n_candidates": len(cands),
        "causal_gene_rank": gene_rank,
        "causal_variant_rank": var_rank,
        "top1": gene_rank == 1, "top3": bool(gene_rank and gene_rank <= 3), "top10": bool(gene_rank and gene_rank <= 10),
        "causal_acmg_class": next((c["acmg_class"] for c in cands if c["variant_id"] in true_vids), None),
    })

    report = cases.get_report(case_id)
    out["report_sections_filled"] = sum(1 for s in report["sections"] if s["content"].strip())
    return out
