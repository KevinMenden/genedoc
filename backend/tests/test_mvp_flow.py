"""MVP 1 flow on the public Kabuki case, offline: scripted model + mocked VEP and gnomAD.

Checks the plumbing from letter to report: seeding, annotation, filtering with phenotype ranking (KMT2D must
beat 90 decoys), candidate storage with computed ACMG class, report writing and scoring.
"""

import re
from pathlib import Path

import httpx
import respx

from conftest import needs_hpo

DEMO = Path(__file__).resolve().parents[1] / "demo"
DECOY_GENES = {
    f"{m.group(1).removeprefix('chr')} {m.group(2)}": m.group(3)
    for m in re.finditer(r"^(chr\w+)\t(\d+)\t.*DECOY_GENE=(\w+)", (DEMO / "background_decoys.vcf").read_text(), re.M)
}


def _vep(request: httpx.Request) -> httpx.Response:
    import json
    out = []
    for inp in json.loads(request.content)["variants"]:
        chrom, pos = inp.split()[:2]
        if f"{chrom} {pos}" == "12 49049834":
            tc = {"gene_symbol": "KMT2D", "transcript_id": "ENST00000301067", "canonical": 1, "mane_select": "NM_003482.4",
                  "consequence_terms": ["stop_gained"], "impact": "HIGH",
                  "hgvsc": "ENST00000301067.12:c.3754C>T", "hgvsp": "ENSP00000301067.7:p.Arg1252Ter"}
        else:
            tc = {"gene_symbol": DECOY_GENES.get(f"{chrom} {pos}", "OTHER"), "transcript_id": "ENST0", "canonical": 1,
                  "consequence_terms": ["stop_gained"], "impact": "HIGH", "hgvsc": "ENST0:c.1A>T", "hgvsp": "ENSP0:p.Lys1Ter"}
        out.append({"input": inp, "most_severe_consequence": tc["consequence_terms"][0], "transcript_consequences": [tc],
                    "colocated_variants": []})
    return httpx.Response(200, json=out)


def _gnomad_absent(request: httpx.Request) -> httpx.Response:
    import json
    aliases = re.findall(r"(v\d+): variant\(", json.loads(request.content)["query"])
    return httpx.Response(200, json={"data": {a: None for a in aliases},
                                     "errors": [{"message": "Variant not found"} for _ in aliases]})


@needs_hpo
@respx.mock
async def test_public_case_letter_to_report(monkeypatch):
    from genedoc import cases, config, db
    from genedoc.cli import run_case
    from genedoc.main import DEMO_DIR, seed_public_case
    from genedoc.scoring import score_case

    monkeypatch.setattr(config.settings, "model", "test")
    respx.post(url__startswith="https://rest.ensembl.org/vep/").mock(side_effect=_vep)
    respx.post("https://gnomad.broadinstitute.org/api").mock(side_effect=_gnomad_absent)

    db.init_db()
    case = seed_public_case(DEMO_DIR / "cases" / "PMID_25142838_P2.case.json")
    cid = case["id"]
    assert len(cases.list_variants(cid)) == 91
    assert cases.list_hpo(cid) == []  # phenotype has to come from the letter

    # Stand-in for the doctor confirming the phenotype the letter describes.
    truth = cases.get_case(cid)["ground_truth"]
    for t in truth["hpo_terms"]:
        cases.upsert_hpo(cid, t["hpo_id"], t["label"], "confirmed", "doctor", None, None, t["excluded"])

    await run_case(cid, ["analyse", "report"], verbose=False)

    s = score_case(cid)
    assert s["causal_gene_rank"] == 1 and s["causal_variant_rank"] == 1
    assert s["causal_acmg_class"] == "Pathogenic"
    assert s["report_sections_filled"] == 2
