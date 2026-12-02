from conftest import needs_hpo


@needs_hpo
def test_search_and_similarity():
    from genedoc.services.hpo import get_index
    idx = get_index()
    assert idx.get("HP:0001250").label == "Seizure"
    hits = [t.id for t in idx.search("seizure")]
    assert "HP:0001250" in hits[:3]
    de = [t.id for t in idx.search("Krampfanfall")]
    assert de, "German labels should be searchable"
    # Cystic-fibrosis-like phenotype should rank CFTR above an unrelated gene.
    terms = ["HP:0006528", "HP:0001508", "HP:0002570", "HP:0004401"]  # chronic lung disease, FTT, steatorrhea, meconium ileus
    ranked = idx.rank_genes(terms, ["CFTR", "SCN1A", "FBN1"])
    assert ranked[0]["gene"] == "CFTR"


@needs_hpo
def test_search_matches_plurals_and_inflections():
    """The agent often searches in the plural or with German endings; the singular label must still come first."""
    from genedoc.services.hpo import get_index
    idx = get_index()
    for q, hpo_id in [("large earlobes", "HP:0009748"), ("große Ohrläppchen", "HP:0009748"),
                      ("prominent fingertip pads", "HP:0001212"), ("kurze 5. Finger", "HP:0009237")]:
        assert idx.search(q, 3)[0].id == hpo_id, (q, [t.label for t in idx.search(q, 3)])
