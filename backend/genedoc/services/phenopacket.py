"""Import GA4GH Phenopackets (v2) as test cases, and build spiked VCFs.

Phenopacket Store cases carry HPO terms and the causal variant. We keep the causal variant as
ground truth (never shown to the agent) and spike it into a background VCF, so the agent sees a
realistic variant list with a known answer.
"""

from __future__ import annotations

import gzip
import json
from pathlib import Path
from typing import Any


ACMG_LABELS = {"PATHOGENIC": "Pathogenic", "LIKELY_PATHOGENIC": "Likely pathogenic",
               "UNCERTAIN_SIGNIFICANCE": "Uncertain significance", "LIKELY_BENIGN": "Likely benign", "BENIGN": "Benign"}


def parse_phenopacket(pp: dict[str, Any]) -> dict[str, Any]:
    subject = pp.get("subject", {})
    age = (((subject.get("timeAtLastEncounter") or {}).get("age")) or {}).get("iso8601duration")
    terms = []
    for f in pp.get("phenotypicFeatures", []):
        t = f.get("type", {})
        if t.get("id", "").startswith("HP:"):
            terms.append({"hpo_id": t["id"], "label": t.get("label", ""), "excluded": bool(f.get("excluded"))})

    diseases, variants = [], []
    for interp in pp.get("interpretations", []):
        diag = interp.get("diagnosis", {})
        if diag.get("disease"):
            diseases.append(diag["disease"])
        for gi in diag.get("genomicInterpretations", []):
            vd = (gi.get("variantInterpretation") or {}).get("variationDescriptor") or {}
            vcf = vd.get("vcfRecord") or {}
            variants.append({
                "gene": (vd.get("geneContext") or {}).get("symbol"),
                "hgvs": [e.get("value") for e in vd.get("expressions", [])],
                "assembly": vcf.get("genomeAssembly"),
                "chrom": vcf.get("chrom"),
                "pos": vcf.get("pos"),
                "ref": vcf.get("ref"),
                "alt": vcf.get("alt"),
                "zygosity": (vd.get("allelicState") or {}).get("label"),
                # Published class, e.g. PATHOGENIC -> "Pathogenic" (the spelling of services/acmg.py).
                "acmg": ACMG_LABELS.get((gi.get("variantInterpretation") or {}).get("acmgPathogenicityClassification", "")),
            })
    return {
        "id": pp.get("id"),
        "sex": subject.get("sex"),
        "age": age,
        "hpo_terms": terms,
        "ground_truth": {"diseases": diseases, "variants": variants},
        "references": [r.get("id") for r in (pp.get("metaData") or {}).get("externalReferences", [])],
    }


def _gt_for(zygosity: str | None) -> str:
    z = (zygosity or "").lower()
    if "homo" in z:
        return "1/1"
    if "hemi" in z:
        return "1"
    return "0/1"


def spike_vcf(background: Path | None, variants: list[dict[str, Any]], out: Path, sample: str = "PROBAND") -> Path:
    """Write a VCF with the causal variants inserted into background records (GRCh38 only)."""
    header = [
        "##fileformat=VCFv4.2",
        "##source=genedoc-spike",
        '##FORMAT=<ID=GT,Number=1,Type=String,Description="Genotype">',
    ]
    records: list[tuple[str, int, str]] = []
    if background:
        opener = gzip.open if background.suffix == ".gz" else open
        with opener(background, "rt") as fh:
            for line in fh:
                if line.startswith("##contig") or line.startswith("##INFO") or line.startswith("##FILTER"):
                    header.append(line.rstrip("\n"))
                if line.startswith("#"):
                    continue
                c = line.rstrip("\n").split("\t")
                rec = "\t".join(c[:8] + ["GT", (c[9].split(":")[0] if len(c) > 9 else "0/1")])
                records.append((c[0], int(c[1]), rec))
    for v in variants:
        if not v.get("chrom") or (v.get("assembly") or "").lower() not in ("hg38", "grch38"):
            continue
        chrom = v["chrom"] if str(v["chrom"]).startswith("chr") else f"chr{v['chrom']}"
        rec = "\t".join([chrom, str(v["pos"]), ".", v["ref"], v["alt"], "60", "PASS", ".", "GT", _gt_for(v.get("zygosity"))])
        records.append((chrom, int(v["pos"]), rec))

    def order(c: str) -> tuple[int, str]:
        k = c.removeprefix("chr")
        return (int(k), "") if k.isdigit() else (100, k)

    records.sort(key=lambda r: (order(r[0]), r[1]))
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w") as fh:
        fh.write("\n".join(header) + "\n")
        fh.write("\t".join(["#CHROM", "POS", "ID", "REF", "ALT", "QUAL", "FILTER", "INFO", "FORMAT", sample]) + "\n")
        for _, _, rec in records:
            fh.write(rec + "\n")
    return out


def load(path: Path) -> dict[str, Any]:
    return parse_phenopacket(json.loads(path.read_text()))
