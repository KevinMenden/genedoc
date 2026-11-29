"""Minimal VCF reader: enough for single-sample or trio VCFs of panel or pre-filtered exome size.

MVP 1 deliberately avoids heavy dependencies (cyvcf2, pysam). Whole-exome VCFs go through
Exomiser in MVP 2, which does its own filtering.
"""

from __future__ import annotations

import gzip
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator


@dataclass
class VcfVariant:
    chrom: str
    pos: int
    ref: str
    alt: str
    qual: float | None
    filter: str
    genotype: str | None
    zygosity: str | None
    gene_hint: str | None = None

    @property
    def variant_id(self) -> str:
        return f"{self.chrom}-{self.pos}-{self.ref}-{self.alt}"


def _open(path: Path):
    if path.suffix == ".gz":
        return gzip.open(path, "rt")
    return open(path, "rt")


def normalise_chrom(chrom: str) -> str:
    c = chrom.removeprefix("chr")
    return "MT" if c == "M" else c


def zygosity_from_gt(gt: str | None, chrom: str) -> str | None:
    if not gt or "." in gt:
        return None
    alleles = gt.replace("|", "/").split("/")
    if len(alleles) == 1:
        return "hemizygous" if alleles[0] != "0" else None
    non_ref = [a for a in alleles if a != "0"]
    if not non_ref:
        return None
    if len(set(alleles)) == 1:
        return "homozygous"
    return "heterozygous"


def parse_vcf(path: Path, sample_index: int = 0, pass_only: bool = True) -> Iterator[VcfVariant]:
    """Yield one VcfVariant per ALT allele carried by the chosen sample."""
    with _open(path) as fh:
        for line in fh:
            if line.startswith("#") or not line.strip():
                continue
            cols = line.rstrip("\n").split("\t")
            if len(cols) < 8:
                continue
            chrom, pos, _id, ref, alts, qual, flt, info = cols[:8]
            if pass_only and flt not in ("PASS", "."):
                continue
            gt = None
            if len(cols) > 9 + sample_index:
                fmt = cols[8].split(":")
                sample = cols[9 + sample_index].split(":")
                if "GT" in fmt and fmt.index("GT") < len(sample):
                    gt = sample[fmt.index("GT")]
            gene_hint = None
            for kv in info.split(";"):
                if kv.startswith("GENE="):
                    gene_hint = kv[5:]
            for i, alt in enumerate(alts.split(","), start=1):
                if alt in ("*", "."):
                    continue
                if gt is not None and str(i) not in gt.replace("|", "/").split("/"):
                    continue  # sample does not carry this allele
                c = normalise_chrom(chrom)
                yield VcfVariant(
                    chrom=c,
                    pos=int(pos),
                    ref=ref,
                    alt=alt,
                    qual=float(qual) if qual not in (".", "") else None,
                    filter=flt,
                    genotype=gt,
                    zygosity=zygosity_from_gt(gt, c),
                    gene_hint=gene_hint,
                )


def to_vep_input(v: VcfVariant) -> str:
    """Ensembl VEP REST 'region' endpoint accepts VCF-like strings."""
    return f"{v.chrom} {v.pos} . {v.ref} {v.alt} . . ."
