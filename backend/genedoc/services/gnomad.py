"""gnomAD v4 GraphQL API: population frequency and gene constraint."""

from __future__ import annotations

from typing import Any

from .http import request_json

URL = "https://gnomad.broadinstitute.org/api"
DATASET = "gnomad_r4"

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


async def variant_frequency(variant_id: str) -> dict[str, Any]:
    """variant_id is chrom-pos-ref-alt on GRCh38, e.g. 7-117559590-ATCT-A."""
    data = await request_json("POST", URL, json_body={"query": VARIANT_Q, "variables": {"id": variant_id, "ds": DATASET}})
    v = (data.get("data") or {}).get("variant")
    errors = [e.get("message", "") for e in data.get("errors", [])]
    if not v:
        # Only a genuine "not found" means absent from gnomAD (PM2 evidence). Any other error must not be
        # mistaken for absence, so surface it instead.
        if errors and not all("not found" in m.lower() for m in errors):
            raise GnomadError(f"gnomAD query failed for {variant_id}: {'; '.join(errors)}")
        return {"variant_id": variant_id, "found": False, "note": "not in gnomAD v4", "af": 0.0, "dataset": DATASET}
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


async def gene_constraint(symbol: str) -> dict[str, Any]:
    data = await request_json("POST", URL, json_body={"query": GENE_Q, "variables": {"g": symbol}})
    g = (data.get("data") or {}).get("gene")
    if data.get("errors") and not g:
        raise GnomadError(f"gnomAD gene query failed for {symbol}: {data['errors'][0].get('message')}")
    if not g:
        return {"gene": symbol, "found": False}
    return {"gene": symbol, "found": True, **(g.get("gnomad_constraint") or {})}
