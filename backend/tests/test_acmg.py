import pytest

from genedoc.services.acmg import classify, parse_code


def test_pathogenic_lof():
    r = classify(["PVS1", "PM2_Supporting", "PP4"])
    assert r.points == 10 and r.classification == "Pathogenic"


def test_likely_pathogenic():
    assert classify(["PS3_Moderate", "PM2_Supporting", "PP3", "PM3"]).classification == "Likely pathogenic"


def test_vus_and_benign():
    assert classify(["PM2_Supporting", "PP3"]).classification == "Uncertain significance"
    assert classify(["BS1", "BP4"]).classification == "Likely benign"
    assert classify(["BA1"]).classification == "Benign"
    assert classify(["BS1", "BS2"]).classification == "Benign"


def test_svi_rules():
    assert parse_code("PM2").strength == "Supporting"
    r = classify(["PP5", "PM2"])
    assert r.points == 1 and any("retired" in w for w in r.warnings)


def test_duplicates_and_conflicts():
    r = classify(["PS3", "PS3_Moderate", "BS3"])
    assert r.points == 0
    assert any("more than once" in w for w in r.warnings)
    assert any("conflicting" in w for w in r.warnings)


def test_unknown_code():
    with pytest.raises(ValueError):
        parse_code("PX9")
