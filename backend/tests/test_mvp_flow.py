"""MVP 1 flow on every public corpus case, offline: scripted model + mocked VEP and gnomAD.

Checks the plumbing from letter to report: seeding, annotation, filtering with phenotype ranking (the causal gene
must beat the 90 decoys unless the case is marked hard), candidate storage with computed ACMG class, report
writing and scoring.
"""

import json
import re

import httpx
import pytest
import respx

from conftest import needs_hpo
from corpus import CASE_FILES, CASE_IDS, decoy_genes, load_meta


def _vep_for(causal: dict, decoys: dict[str, str]):
    """Mock VEP: the causal variant and every decoy become a HIGH-impact stop in their gene (all pass the filter)."""
    def _vep(request: httpx.Request) -> httpx.Response:
        out = []
        for inp in json.loads(request.content)["variants"]:
            chrom, pos = inp.split()[:2]
            key = f"{chrom} {pos}"
            gene = causal["gene"] if key == f"{causal['chrom'].removeprefix('chr')} {causal['pos']}" else decoys.get(key, "OTHER")
            tc = {"gene_symbol": gene, "transcript_id": "ENST0", "canonical": 1, "consequence_terms": ["stop_gained"],
                  "impact": "HIGH", "hgvsc": "ENST0:c.1A>T", "hgvsp": "ENSP0:p.Lys1Ter"}
            out.append({"input": inp, "most_severe_consequence": "stop_gained", "transcript_consequences": [tc],
                        "colocated_variants": []})
        return httpx.Response(200, json=out)
    return _vep


def _gnomad_absent(request: httpx.Request) -> httpx.Response:
    aliases = re.findall(r"(v\d+): variant\(", json.loads(request.content)["query"])
    return httpx.Response(200, json={"data": {a: None for a in aliases},
                                     "errors": [{"message": "Variant not found"} for _ in aliases]})


@needs_hpo
@respx.mock
@pytest.mark.parametrize("case_file", CASE_FILES, ids=CASE_IDS)
async def test_public_case_letter_to_report(monkeypatch, case_file):
    from genedoc import cases, config, db
    from genedoc.cli import run_case
    from genedoc.main import seed_public_case
    from genedoc.scoring import score_case

    meta = load_meta(case_file.name.removesuffix(".case.json"))
    monkeypatch.setattr(config.settings, "model", "test")
    db.init_db()
    case = seed_public_case(case_file)
    cid = case["id"]
    truth = cases.get_case(cid)["ground_truth"]
    causal = truth["variants"][0]
    assert truth["held_out"] == meta["held_out"] and truth["difficulty"] == meta["difficulty"]

    respx.post(url__startswith="https://rest.ensembl.org/vep/").mock(side_effect=_vep_for(causal, decoy_genes(meta)))
    respx.post("https://gnomad.broadinstitute.org/api").mock(side_effect=_gnomad_absent)

    variants = cases.list_variants(cid)
    assert len(variants) == 91  # 90 decoys + the causal variant
    assert cases.list_hpo(cid) == []  # phenotype has to come from the letter
    # Zygosity of the spiked variant follows the phenopacket.
    spiked = next(v for v in variants if v["pos"] == causal["pos"])
    assert spiked["zygosity"] == causal["zygosity"]

    # Stand-in for the doctor confirming the phenotype the letter describes.
    for t in truth["hpo_terms"]:
        cases.upsert_hpo(cid, t["hpo_id"], t["label"], "confirmed", "doctor", None, None, t["excluded"])

    await run_case(cid, ["analyse", "report"], verbose=False)

    s = score_case(cid)
    if meta["difficulty"] != "hard":
        assert s["causal_gene_rank"] == 1 and s["causal_variant_rank"] == 1
        assert s["causal_acmg_class"] == "Pathogenic"
    assert s["report_sections_filled"] == 2
