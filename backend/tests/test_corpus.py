"""The public test corpus (demo/cases): static checks on every case, plus the offline phenotype ranking.

A case is only useful if its letter really says what its phenopacket says, so the checks here guard the
mistakes found by hand before: a letter that skips excluded findings, or values that contradict the HPO term.
"""

import json
import re

import pytest

from conftest import needs_hpo
from corpus import CASE_IDS, CASES_DIR, DEMO, NEGATION, background_path, decoy_genes, load_meta

DIFFICULTIES = {"easy", "medium", "hard"}


def _pp(meta: dict) -> dict:
    return json.loads((CASES_DIR / meta["phenopacket"]).read_text())


def test_corpus_size_and_mix():
    metas = [load_meta(c) for c in CASE_IDS]
    assert 10 <= len(metas) <= 20
    assert sum(m.get("held_out", False) for m in metas) >= 3  # held-out set, published in 2026
    assert {m["difficulty"] for m in metas} == DIFFICULTIES
    inh = {(_pp(m)["interpretations"][0]["diagnosis"]["genomicInterpretations"][0]["variantInterpretation"]
            ["variationDescriptor"]["allelicState"]["label"]) for m in metas}
    assert {"heterozygous", "homozygous", "hemizygous"} <= inh


def test_license_kept():
    assert (CASES_DIR / "LICENSE.phenopacket-store").read_text().startswith("BSD 3-Clause License")


@pytest.mark.parametrize("case_id", CASE_IDS)
def test_letter_names_every_finding(case_id):
    meta = load_meta(case_id)
    pp = _pp(meta)
    text = meta["clinical_text"]
    assert text.startswith("SYNTHETISCHES ZUWEISUNGSSCHREIBEN")
    assert "Keine echten Patientendaten" in text
    assert meta["letter_notes"].strip()

    features = {f["type"]["id"]: f for f in pp["phenotypicFeatures"]}
    terms = meta["letter_terms"]
    assert set(terms) == set(features), "letter_terms must cover exactly the phenopacket's terms"
    sentences = re.split(r"(?<=[.;:])\s+|\n", text)
    for hpo_id, phrase in terms.items():
        label = features[hpo_id]["type"]["label"]
        hits = [s for s in sentences if phrase.lower() in s.lower()]
        assert hits, f"{case_id}: letter does not say {phrase!r} ({hpo_id} {label})"
        if features[hpo_id].get("excluded"):
            assert any(NEGATION.search(s) for s in hits), f"{case_id}: excluded {label} is not negated in the letter"


@pytest.mark.parametrize("case_id", CASE_IDS)
def test_case_metadata(case_id):
    meta = load_meta(case_id)
    assert meta["difficulty"] in DIFFICULTIES
    assert isinstance(meta["held_out"], bool)
    assert re.fullmatch(r"\d{4}(-\d{2})?", meta["published"])
    assert meta["held_out"] == (int(meta["published"][:4]) >= 2026)  # newer than the models' training data
    pp = _pp(meta)
    variants = [gi["variantInterpretation"]["variationDescriptor"]
                for it in pp["interpretations"] for gi in it["diagnosis"]["genomicInterpretations"]]
    assert len(variants) == 1
    v = variants[0]["vcfRecord"]
    assert v["genomeAssembly"] == "hg38" and v["ref"] and v["alt"]
    bg = background_path(meta)
    assert bg.exists()
    decoys = decoy_genes(meta)
    assert len(decoys) == 90
    assert variants[0]["geneContext"]["symbol"] not in decoys.values()  # the causal gene is not its own decoy
    assert f"{v['chrom'].removeprefix('chr')} {v['pos']}" not in decoys


@needs_hpo
@pytest.mark.parametrize("case_id", CASE_IDS)
def test_offline_phenotype_ranking(case_id):
    """With the published observed HPO terms, the causal gene ranks first among the 91 genes of the VCF
    (ties count as first), or the case is marked hard: then it must still be in the top 5."""
    from genedoc.services.hpo import get_index

    meta = load_meta(case_id)
    pp = _pp(meta)
    gene = pp["interpretations"][0]["diagnosis"]["genomicInterpretations"][0]["variantInterpretation"][
        "variationDescriptor"]["geneContext"]["symbol"]
    observed = [f["type"]["id"] for f in pp["phenotypicFeatures"] if not f.get("excluded")]
    genes = sorted(set(decoy_genes(meta).values()) | {gene})
    ranked = get_index().rank_genes(observed, genes, limit=len(genes))
    scores = {r["gene"]: r["score"] for r in ranked}
    better = sum(1 for g, s in scores.items() if s > scores[gene] + 1e-9)
    assert gene in scores
    if meta["difficulty"] == "hard":
        assert better < 5
    else:
        assert better == 0, f"{case_id}: {gene} is not first by phenotype ({ranked[:3]})"
