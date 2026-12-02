"""MVP 1 flow on every public corpus case, offline: scripted model + mocked VEP and gnomAD.

Checks the plumbing from letter to report: seeding, annotation, filtering with phenotype ranking (the causal gene
must beat the 90 decoys unless the case is marked hard), candidate storage with computed ACMG class, report
writing and scoring.
"""

import pytest
import respx

from conftest import needs_hpo
from corpus import CASE_FILES, CASE_IDS, genes_by_pos, load_meta, mock_gnomad_absent, mock_vep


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

    respx.post(url__startswith="https://rest.ensembl.org/vep/").mock(
        side_effect=mock_vep(genes_by_pos([case_file.name.removesuffix(".case.json")])))
    respx.post("https://gnomad.broadinstitute.org/api").mock(side_effect=mock_gnomad_absent)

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
        assert s["expected_acmg_class"] == "Pathogenic" and s["acmg_agrees"] is True
        assert s["causal_variants"][0]["rank"] == 1 and s["all_variants_top10"]
    assert s["report_sections_filled"] == 2
