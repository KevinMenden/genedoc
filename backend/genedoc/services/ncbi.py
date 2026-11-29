"""NCBI E-utilities: ClinVar and PubMed.

Every PubMed record the agent sees is fetched here and remembered per run, so the report can only
cite PMIDs that were actually retrieved (see agent/tools.py: citation check).
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from typing import Any

from ..config import settings
from .http import request_json

EUTILS = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"


def _base() -> dict[str, str]:
    p = {"tool": "genedoc"}
    if settings.ncbi_email:
        p["email"] = settings.ncbi_email
    if settings.ncbi_api_key:
        p["api_key"] = settings.ncbi_api_key
    return p


async def _esearch(db: str, term: str, retmax: int = 20) -> list[str]:
    data = await request_json("GET", f"{EUTILS}/esearch.fcgi", params={**_base(), "db": db, "term": term, "retmode": "json", "retmax": retmax})
    return data.get("esearchresult", {}).get("idlist", [])


async def _esummary(db: str, ids: list[str]) -> dict[str, Any]:
    if not ids:
        return {}
    data = await request_json("GET", f"{EUTILS}/esummary.fcgi", params={**_base(), "db": db, "id": ",".join(ids), "retmode": "json"})
    res = data.get("result", {})
    return {uid: res[uid] for uid in res.get("uids", [])}


# ---------------- ClinVar ----------------

def _clinvar_record(uid: str, r: dict) -> dict[str, Any]:
    germ = r.get("germline_classification") or r.get("clinical_significance") or {}
    traits = [t.get("trait_name") for t in germ.get("trait_set", []) if t.get("trait_name")]
    return {
        "clinvar_id": uid,
        "accession": r.get("accession"),
        "title": r.get("title"),
        "classification": germ.get("description"),
        "review_status": germ.get("review_status"),
        "last_evaluated": germ.get("last_evaluated"),
        "conditions": traits[:6],
        "genes": [g.get("symbol") for g in r.get("genes", [])],
        "molecular_consequences": r.get("molecular_consequence_list"),
        "url": f"https://www.ncbi.nlm.nih.gov/clinvar/variation/{uid}/",
    }


async def clinvar_lookup(query: str, retmax: int = 10) -> list[dict[str, Any]]:
    """Query by rsID, HGVS (e.g. 'NM_000492.4:c.1521_1523del') or gene ('CFTR[gene]')."""
    ids = await _esearch("clinvar", query, retmax)
    summ = await _esummary("clinvar", ids)
    return [_clinvar_record(uid, r) for uid, r in summ.items()]


async def clinvar_gene_summary(gene: str, retmax: int = 200) -> dict[str, Any]:
    """Counts of P/LP variants in a gene, as context for PVS1/PM1/PP2-type reasoning."""
    ids = await _esearch("clinvar", f"{gene}[gene] AND (clinsig_pathogenic[prop] OR clinsig_likely_pathogenic[prop])", retmax)
    summ = await _esummary("clinvar", ids[:retmax])
    recs = [_clinvar_record(u, r) for u, r in summ.items()]
    by_cons: dict[str, int] = {}
    for r in recs:
        for c in r.get("molecular_consequences") or ["unknown"]:
            by_cons[c] = by_cons.get(c, 0) + 1
    return {"gene": gene, "n_pathogenic_or_likely_sampled": len(recs), "by_consequence": by_cons}


# ---------------- PubMed ----------------

async def pubmed_search(query: str, retmax: int = 10) -> list[dict[str, Any]]:
    ids = await _esearch("pubmed", query, retmax)
    summ = await _esummary("pubmed", ids)
    out = []
    for uid, r in summ.items():
        out.append({
            "pmid": uid,
            "title": r.get("title"),
            "journal": r.get("fulljournalname") or r.get("source"),
            "year": (r.get("pubdate") or "")[:4],
            "first_author": (r.get("authors") or [{}])[0].get("name"),
        })
    return out


async def pubmed_fetch(pmids: list[str]) -> list[dict[str, Any]]:
    pmids = [p for p in pmids if re.fullmatch(r"\d{1,9}", p)]
    if not pmids:
        return []
    xml = await request_json(
        "GET", f"{EUTILS}/efetch.fcgi",
        params={**_base(), "db": "pubmed", "id": ",".join(pmids), "retmode": "xml", "rettype": "abstract"},
        as_text=True,
    )
    root = ET.fromstring(xml)
    out = []
    for art in root.findall(".//PubmedArticle"):
        pmid = art.findtext(".//MedlineCitation/PMID")
        title = "".join(art.find(".//ArticleTitle").itertext()) if art.find(".//ArticleTitle") is not None else ""
        abstract = " ".join("".join(a.itertext()) for a in art.findall(".//Abstract/AbstractText"))
        year = art.findtext(".//JournalIssue/PubDate/Year") or art.findtext(".//ArticleDate/Year") or ""
        authors = art.findall(".//AuthorList/Author")
        first = authors[0].findtext("LastName") if authors else None
        out.append({
            "pmid": pmid,
            "title": title,
            "year": year,
            "first_author": first,
            "journal": art.findtext(".//Journal/Title"),
            "abstract": abstract[:6000],
            "url": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
        })
    return out
