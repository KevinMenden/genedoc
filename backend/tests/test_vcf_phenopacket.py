from pathlib import Path
import respx

from genedoc.services import phenopacket
from genedoc.services.vcf import parse_vcf, to_vep_input

DEMO = Path(__file__).resolve().parents[1] / "demo"


def test_parse_demo_vcf():
    vs = list(parse_vcf(DEMO / "demo.vcf"))
    assert len(vs) == 7
    f508 = next(v for v in vs if v.pos == 117559590)
    assert f508.variant_id == "7-117559590-ATCT-A"
    assert f508.zygosity == "heterozygous"
    assert to_vep_input(f508) == "7 117559590 . ATCT A . . ."


def test_multiallelic_and_filter(tmp_path):
    p = tmp_path / "x.vcf"
    p.write_text(
        "##fileformat=VCFv4.2\n#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tS\n"
        "chr1\t100\t.\tA\tC,G\t50\tPASS\t.\tGT\t1/2\n"
        "chr1\t200\t.\tA\tT\t50\tLowQual\t.\tGT\t0/1\n"
        "chrX\t300\t.\tA\tT\t50\tPASS\t.\tGT\t1\n"
        "chr2\t400\t.\tA\tT,C\t50\tPASS\t.\tGT\t0/2\n"
    )
    vs = list(parse_vcf(p))
    assert [v.variant_id for v in vs] == ["1-100-A-C", "1-100-A-G", "X-300-A-T", "2-400-A-C"]
    assert vs[2].zygosity == "hemizygous"


def test_phenopacket_parse_and_spike(tmp_path):
    pp = {
        "id": "PMID_1_P1",
        "subject": {"sex": "FEMALE", "timeAtLastEncounter": {"age": {"iso8601duration": "P3Y"}}},
        "phenotypicFeatures": [{"type": {"id": "HP:0001250", "label": "Seizure"}},
                               {"type": {"id": "HP:0001263", "label": "Global developmental delay"}, "excluded": True}],
        "interpretations": [{"diagnosis": {"disease": {"id": "OMIM:1", "label": "X"}, "genomicInterpretations": [
            {"variantInterpretation": {"variationDescriptor": {
                "geneContext": {"symbol": "SCN1A"},
                "expressions": [{"syntax": "hgvs.c", "value": "NM_001165963.4:c.1A>G"}],
                "vcfRecord": {"genomeAssembly": "hg38", "chrom": "chr2", "pos": 166000000, "ref": "A", "alt": "G"},
                "allelicState": {"label": "heterozygous"}}}}]}}],
    }
    parsed = phenopacket.parse_phenopacket(pp)
    assert parsed["hpo_terms"][1]["excluded"] is True
    out = phenopacket.spike_vcf(DEMO / "background.vcf", parsed["ground_truth"]["variants"], tmp_path / "s.vcf")
    ids = [v.variant_id for v in parse_vcf(out)]
    assert "2-166000000-A-G" in ids and len(ids) == 6
    assert ids == sorted(ids, key=lambda i: (int(i.split("-")[0]) if i.split("-")[0].isdigit() else 99, int(i.split("-")[1])))


@respx.mock
async def test_gnomad_errors_are_not_absence():
    """A schema or server error from gnomAD must not be read as 'absent from gnomAD' (which would support PM2)."""
    import httpx
    import pytest
    from genedoc.services import gnomad
    route = respx.post("https://gnomad.broadinstitute.org/api")
    route.mock(return_value=httpx.Response(200, json={"data": {"variant": None}, "errors": [{"message": "Variant not found"}]}))
    assert (await gnomad.variant_frequency("1-100-A-G"))["found"] is False
    route.mock(return_value=httpx.Response(200, json={"errors": [{"message": 'Cannot query field "ac_hom"'}]}))
    with pytest.raises(gnomad.GnomadError):
        await gnomad.variant_frequency("1-101-A-G")


@respx.mock
async def test_gnomad_batches_with_aliases():
    """Many variants go out BATCH per query; absent, present and failed batches are told apart."""
    import json
    import re
    import httpx
    from genedoc.services import gnomad
    seen = []

    def answer(request: httpx.Request) -> httpx.Response:
        q = json.loads(request.content)["query"]
        pairs = re.findall(r'(v\d+): variant\(variantId: "([^"]+)"', q)
        seen.append(len(pairs))
        if any(vid == "3-1-A-G" for _, vid in pairs):
            return httpx.Response(200, json={"errors": [{"message": "Query is too expensive (30). Maximum allowed cost is 25."}]})
        data = {a: ({"variant_id": vid, "exome": {"ac": 1, "an": 100, "ac_hom": 0, "filters": []}, "genome": None}
                    if vid.startswith("1-") else None) for a, vid in pairs}
        return httpx.Response(200, json={"data": data, "errors": [{"message": "Variant not found"}]})

    respx.post("https://gnomad.broadinstitute.org/api").mock(side_effect=answer)
    ids = [f"1-{i}-A-G" for i in range(gnomad.BATCH)] + ["2-5-A-G", "3-1-A-G"]
    out = await gnomad.variant_frequencies(ids)
    assert seen == [gnomad.BATCH, 2]
    assert out["1-0-A-G"]["found"] is True and out["1-0-A-G"]["af"] == 0.01
    assert "error" in out["2-5-A-G"] and "error" in out["3-1-A-G"]  # a failed batch is never "absent"
