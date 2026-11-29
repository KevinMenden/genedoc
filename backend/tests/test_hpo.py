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
