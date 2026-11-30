"""Variant annotation with the Ensembl VEP REST API (GRCh38).

Public REST is fine for test cases of up to a few thousand variants. With the plugins enabled the
server needs roughly 1 s per variant, so we send small batches in parallel with a generous timeout.
For whole exomes, MVP 2 switches to a local VEP or to Exomiser's own annotation.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import httpx

from .http import request_json

log = logging.getLogger(__name__)

VEP_URL = "https://rest.ensembl.org/vep/human/region"
BATCH = 25
TIMEOUT = 240.0
BASE_PARAMS = {"hgvs": 1, "canonical": 1, "mane": 1, "numbers": 1, "variant_class": 1}
PLUGIN_PARAMS = {"REVEL": 1, "AlphaMissense": 1, "SpliceAI": 2, "CADD": 1, "LoF": 1}

IMPACT_ORDER = {"HIGH": 0, "MODERATE": 1, "LOW": 2, "MODIFIER": 3}

SCORE_KEYS = ("revel", "alphamissense", "spliceai", "cadd_phred", "cadd_raw", "sift_prediction",
              "polyphen_prediction", "lof", "lof_filter", "lof_flags")


def _pick_transcript(tcs: list[dict]) -> dict | None:
    if not tcs:
        return None
    def key(t: dict):
        return (
            0 if t.get("mane_select") else 1,
            0 if t.get("canonical") else 1,
            IMPACT_ORDER.get(t.get("impact", "MODIFIER"), 3),
        )
    return sorted(tcs, key=key)[0]


def summarise(rec: dict) -> dict[str, Any]:
    tc = _pick_transcript(rec.get("transcript_consequences", []))
    out: dict[str, Any] = {
        "most_severe_consequence": rec.get("most_severe_consequence"),
        "variant_class": rec.get("variant_class"),
        "rsids": [c["id"] for c in rec.get("colocated_variants", []) if str(c.get("id", "")).startswith("rs")],
    }
    if tc:
        out.update({
            "gene": tc.get("gene_symbol"),
            "gene_id": tc.get("gene_id"),
            "hgnc_id": tc.get("hgnc_id"),
            "transcript": tc.get("transcript_id"),
            "mane_select": tc.get("mane_select"),
            "consequence": ",".join(tc.get("consequence_terms", [])),
            "impact": tc.get("impact"),
            "hgvsc": tc.get("hgvsc"),
            "hgvsp": tc.get("hgvsp"),
            "exon": tc.get("exon"),
            "intron": tc.get("intron"),
        })
        for k in SCORE_KEYS:
            if k in tc:
                out[k] = tc[k]
    # Known clinical significance from colocated variants (ClinVar via Ensembl), if present.
    sig = sorted({s for c in rec.get("colocated_variants", []) for s in c.get("clin_sig", [])})
    if sig:
        out["ensembl_clin_sig"] = sig
    return out


async def _annotate_batch(batch: list[str]) -> list[dict]:
    body = {"variants": batch}
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    try:
        return await request_json("POST", VEP_URL, params={**BASE_PARAMS, **PLUGIN_PARAMS}, json_body=body,
                                  headers=headers, timeout=TIMEOUT)
    except httpx.HTTPStatusError as e:
        if e.response.status_code != 400:
            raise
        log.warning("VEP rejected plugin options, retrying without plugins: %s", e.response.text[:200])
        return await request_json("POST", VEP_URL, params=BASE_PARAMS, json_body=body, headers=headers,
                                  timeout=TIMEOUT)


async def annotate(vep_inputs: list[str]) -> list[dict[str, Any]]:
    """Annotate VCF-style input strings; returns one summary per input, in input order where possible."""
    batches = [vep_inputs[i : i + BATCH] for i in range(0, len(vep_inputs), BATCH)]
    results: dict[str, dict] = {}
    for data in await asyncio.gather(*(_annotate_batch(b) for b in batches)):
        for rec in data:
            results[rec.get("input", "")] = summarise(rec)
    return [results.get(v, {"error": "no VEP result"}) for v in vep_inputs]
