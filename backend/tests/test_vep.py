"""VEP client: small parallel batches, input order kept, timeouts retried."""

import asyncio
import json

import httpx
import respx

from genedoc.services import vep


def _echo(request: httpx.Request) -> httpx.Response:
    recs = [{"input": i, "most_severe_consequence": "missense_variant", "transcript_consequences": [
        {"gene_symbol": "G" + i.split()[1], "canonical": 1, "impact": "MODERATE", "consequence_terms": ["missense_variant"],
         "revel": 0.9, "cadd_phred": 30}]} for i in json.loads(request.content)["variants"]]
    return httpx.Response(200, json=recs)


@respx.mock
def test_annotate_batches_in_parallel_and_keeps_order():
    route = respx.post(vep.VEP_URL).mock(side_effect=_echo)
    inputs = [f"1 {1000 + i} . A G . . ." for i in range(vep.BATCH * 2 + 3)]
    out = asyncio.run(vep.annotate(inputs))
    assert route.call_count == 3
    assert [o["gene"] for o in out] == [f"G{1000 + i}" for i in range(len(inputs))]
    assert out[0]["revel"] == 0.9 and out[0]["cadd_phred"] == 30


@respx.mock
def test_annotate_retries_read_timeout():
    calls = {"n": 0}

    def flaky(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            raise httpx.ReadTimeout("slow VEP", request=request)
        return _echo(request)

    respx.post(vep.VEP_URL).mock(side_effect=flaky)
    out = asyncio.run(vep.annotate(["2 5000 . C T . . ."]))
    assert calls["n"] == 2 and out[0]["gene"] == "G5000"
