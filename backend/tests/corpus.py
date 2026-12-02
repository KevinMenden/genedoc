"""Helpers for the public test corpus in demo/cases (shared by the corpus tests)."""

import json
import re
from pathlib import Path

DEMO = Path(__file__).resolve().parents[1] / "demo"
CASES_DIR = DEMO / "cases"
CASE_FILES = sorted(CASES_DIR.glob("*.case.json"))
CASE_IDS = [p.name.removesuffix(".case.json") for p in CASE_FILES]

NEGATION = re.compile(
    r"\b(kein|keine|keiner|keinen|keinem|nicht|ohne|weder|Normbereich|normal|unauffällig|regelrecht|negativ|"
    r"seitengleich|ausgeschlossen)", re.I)


def load_meta(case_id: str) -> dict:
    return json.loads((CASES_DIR / f"{case_id}.case.json").read_text())


def background_path(meta: dict) -> Path:
    return (CASES_DIR / meta["background"]).resolve()


def decoy_genes(meta: dict) -> dict[str, str]:
    """'chrom pos' (no 'chr') -> decoy gene symbol, from the DECOY_GENE INFO field of the background VCF."""
    return {
        f"{m.group(1).removeprefix('chr')} {m.group(2)}": m.group(3)
        for m in re.finditer(r"^(chr\w+)\t(\d+)\t.*DECOY_GENE=(\w+)", background_path(meta).read_text(), re.M)
    }


def causal_variant(meta: dict) -> dict:
    pp = json.loads((CASES_DIR / meta["phenopacket"]).read_text())
    vd = pp["interpretations"][0]["diagnosis"]["genomicInterpretations"][0]["variantInterpretation"]["variationDescriptor"]
    return {"gene": vd["geneContext"]["symbol"], **vd["vcfRecord"]}


def mock_vep(genes_by_pos: dict[str, str]):
    """Mock VEP: every variant becomes a HIGH-impact stop in its gene ('chrom pos' without 'chr' -> symbol), so
    all pass the filter and phenotype decides the ranking."""
    import httpx

    def _vep(request: httpx.Request) -> httpx.Response:
        out = []
        for inp in json.loads(request.content)["variants"]:
            chrom, pos = inp.split()[:2]
            tc = {"gene_symbol": genes_by_pos.get(f"{chrom} {pos}", "OTHER"), "transcript_id": "ENST0", "canonical": 1,
                  "consequence_terms": ["stop_gained"], "impact": "HIGH", "hgvsc": "ENST0:c.1A>T",
                  "hgvsp": "ENSP0:p.Lys1Ter"}
            out.append({"input": inp, "most_severe_consequence": "stop_gained", "transcript_consequences": [tc],
                        "colocated_variants": []})
        return httpx.Response(200, json=out)
    return _vep


def mock_gnomad_absent(request):
    """Mock gnomAD: no variant is in gnomAD."""
    import httpx

    aliases = re.findall(r"(v\d+): variant\(", json.loads(request.content)["query"])
    return httpx.Response(200, json={"data": {a: None for a in aliases},
                                     "errors": [{"message": "Variant not found"} for _ in aliases]})


def genes_by_pos(case_ids: list[str]) -> dict[str, str]:
    """Positions of the causal variants and the decoys of these cases, to their gene."""
    out: dict[str, str] = {}
    for cid in case_ids:
        meta = load_meta(cid)
        out.update(decoy_genes(meta))
        v = causal_variant(meta)
        out[f"{v['chrom'].removeprefix('chr')} {v['pos']}"] = v["gene"]
    return out
