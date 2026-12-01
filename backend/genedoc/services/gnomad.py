"""gnomAD v4 GraphQL API: population frequency and gene constraint.

The public API allows a query cost of 25 (one per variant) and about 10 requests per minute per client; past
that it answers 429, or 400 "Query is too expensive". So case annotation asks for up to 20 variants per query
through GraphQL aliases instead of one request per variant.
"""

from __future__ import annotations

import json
from typing import Any

from .http import request_json

URL = "https://gnomad.broadinstitute.org/api"
DATASET = "gnomad_r4"
BATCH = 20

_SEQ_FIELDS = "ac an ac_hom ac_hemi filters faf95 { popmax popmax_population }"

VARIANT_Q = f"""
query Variant($id: String!, $ds: DatasetId!) {{
  variant(variantId: $id, dataset: $ds) {{
    variant_id
    exome {{ {_SEQ_FIELDS} }}
    genome {{ {_SEQ_FIELDS} }}
  }}
}}"""

GENE_Q = """
query Gene($g: String!) {
  gene(gene_symbol: $g, reference_genome: GRCh38) {
    symbol
    gnomad_constraint { pli oe_lof oe_lof_lower oe_lof_upper oe_mis mis_z lof_z }
  }
}"""


class GnomadError(RuntimeError):
    pass


def _af(d: dict | None) -> float | None:
    if not d or not d.get("an"):
        return None
    return d["ac"] / d["an"]


def _not_found(variant_id: str) -> dict[str, Any]:
    return {"variant_id": variant_id, "found": False, "note": "not in gnomAD v4", "af": 0.0, "dataset": DATASET}


def _summarise(variant_id: str, v: dict) -> dict[str, Any]:
    ex, ge = v.get("exome"), v.get("genome")
    ac = sum((d or {}).get("ac", 0) for d in (ex, ge))
    an = sum((d or {}).get("an", 0) for d in (ex, ge))
    hom = sum((d or {}).get("ac_hom", 0) or 0 for d in (ex, ge))
    faf = max(((d or {}).get("faf95") or {}).get("popmax") or 0 for d in (ex, ge))
    return {
        "variant_id": variant_id,
        "found": True,
        "af": ac / an if an else None,
        "ac": ac,
        "an": an,
        "homozygotes": hom,
        "faf95_popmax": faf,
        "exome_af": _af(ex),
        "genome_af": _af(ge),
        "filters": sorted({f for d in (ex, ge) if d for f in d.get("filters", [])}),
        "dataset": DATASET,
    }


def _real_errors(data: dict) -> list[str]:
    """Errors other than "Variant not found". Only a genuine "not found" means absent from gnomAD (PM2
    evidence); any other error must not be mistaken for absence, so it is surfaced instead."""
    return [m for m in (e.get("message", "") for e in data.get("errors", [])) if "not found" not in m.lower()]


async def variant_frequency(variant_id: str) -> dict[str, Any]:
    """variant_id is chrom-pos-ref-alt on GRCh38, e.g. 7-117559590-ATCT-A."""
    data = await request_json("POST", URL, json_body={"query": VARIANT_Q, "variables": {"id": variant_id, "ds": DATASET}})
    v = (data.get("data") or {}).get("variant")
    if not v:
        if errs := _real_errors(data):
            raise GnomadError(f"gnomAD query failed for {variant_id}: {'; '.join(errs)}")
        return _not_found(variant_id)
    return _summarise(variant_id, v)


async def variant_frequencies(variant_ids: list[str]) -> dict[str, dict[str, Any]]:
    """Frequencies for many variants, BATCH per request. A failed batch gives {"error": ...} for its variants."""
    out: dict[str, dict[str, Any]] = {}
    for i in range(0, len(variant_ids), BATCH):
        chunk = variant_ids[i : i + BATCH]
        fields = f"variant_id exome {{ {_SEQ_FIELDS} }} genome {{ {_SEQ_FIELDS} }}"
        query = "query {\n" + "\n".join(
            f"  v{j}: variant(variantId: {json.dumps(vid)}, dataset: {DATASET}) {{ {fields} }}"
            for j, vid in enumerate(chunk)) + "\n}"
        try:
            data = await request_json("POST", URL, json_body={"query": query})
        except Exception as e:  # noqa: BLE001 - report per variant, keep annotating
            out.update({vid: {"error": f"gnomAD request failed: {str(e)[:150]}"} for vid in chunk})
            continue
        results, errs = data.get("data") or {}, _real_errors(data)
        for j, vid in enumerate(chunk):
            v = results.get(f"v{j}")
            if v:
                out[vid] = _summarise(vid, v)
            elif errs or f"v{j}" not in results:
                out[vid] = {"error": f"gnomAD query failed: {'; '.join(errs)[:150] or 'no result'}"}
            else:
                out[vid] = _not_found(vid)
    return out


async def gene_constraint(symbol: str) -> dict[str, Any]:
    data = await request_json("POST", URL, json_body={"query": GENE_Q, "variables": {"g": symbol}})
    g = (data.get("data") or {}).get("gene")
    if data.get("errors") and not g:
        raise GnomadError(f"gnomAD gene query failed for {symbol}: {data['errors'][0].get('message')}")
    if not g:
        return {"gene": symbol, "found": False}
    return {"gene": symbol, "found": True, **(g.get("gnomad_constraint") or {})}
