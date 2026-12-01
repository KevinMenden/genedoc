"""Build a decoy background VCF from Phenopacket Store variants in other genes.

Real exomes carry several heterozygous pathogenic variants in recessive genes (carrier status) and, rarely,
in dominant genes. We mimic that: mostly variants from autosomal-recessive genes, a few from dominant genes,
all heterozygous, none in the excluded genes. The result is a hard but realistic test of phenotype matching.

Usage:
  python scripts/build_decoy_background.py PHENOPACKET_STORE_DIR HPO_REFERENCE_DIR OUT.vcf \
      --exclude KMT2D KDM6A --n-recessive 80 --n-dominant 10 --seed 1
"""

from __future__ import annotations

import argparse
import csv
import glob
import json
import random
from collections import defaultdict
from pathlib import Path

AR, AD = "HP:0000007", "HP:0000006"


def gene_inheritance(ref_dir: Path) -> dict[str, set[str]]:
    inh: dict[str, set[str]] = defaultdict(set)
    with (ref_dir / "genes_to_phenotype.txt").open() as fh:
        for row in csv.DictReader(fh, delimiter="\t"):
            if row["hpo_id"] in (AR, AD):
                inh[row["gene_symbol"]].add(row["hpo_id"])
    return inh


def collect(store: Path) -> dict[str, list[dict]]:
    by_gene: dict[str, list[dict]] = defaultdict(list)
    seen = set()
    for f in sorted(glob.glob(str(store / "notebooks/*/phenopackets/*.json"))):
        try:
            pp = json.loads(Path(f).read_text())
        except (json.JSONDecodeError, OSError):
            continue
        for interp in pp.get("interpretations", []):
            for gi in interp.get("diagnosis", {}).get("genomicInterpretations", []):
                vd = (gi.get("variantInterpretation") or {}).get("variationDescriptor") or {}
                v = vd.get("vcfRecord")
                gene = (vd.get("geneContext") or {}).get("symbol")
                if not v or not gene or (v.get("genomeAssembly") or "").lower() not in ("hg38", "grch38"):
                    continue
                if not all(str(v.get(k, "")).strip() for k in ("chrom", "pos", "ref", "alt")):
                    continue
                if len(v["ref"]) > 50 or len(v["alt"]) > 50 or "<" in v["alt"]:
                    continue
                key = (v["chrom"], int(v["pos"]), v["ref"], v["alt"])
                if key in seen:
                    continue
                seen.add(key)
                by_gene[gene].append({"chrom": v["chrom"], "pos": int(v["pos"]), "ref": v["ref"], "alt": v["alt"]})
    return by_gene


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("store", type=Path)
    ap.add_argument("ref_dir", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--exclude", nargs="*", default=[])
    ap.add_argument("--n-recessive", type=int, default=80)
    ap.add_argument("--n-dominant", type=int, default=10)
    ap.add_argument("--seed", type=int, default=1)
    args = ap.parse_args()

    rng = random.Random(args.seed)
    inh = gene_inheritance(args.ref_dir)
    by_gene = collect(args.store)
    excluded = set(args.exclude)
    recessive = sorted(g for g in by_gene if g not in excluded and inh.get(g) == {AR})
    dominant = sorted(g for g in by_gene if g not in excluded and inh.get(g) == {AD})
    picks = [(g, rng.choice(by_gene[g])) for g in rng.sample(recessive, min(args.n_recessive, len(recessive)))]
    picks += [(g, rng.choice(by_gene[g])) for g in rng.sample(dominant, min(args.n_dominant, len(dominant)))]

    def order(c: str) -> tuple[int, str]:
        k = c.removeprefix("chr")
        return (int(k), "") if k.isdigit() else (100, k)

    picks.sort(key=lambda p: (order(p[1]["chrom"]), p[1]["pos"]))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w") as fh:
        fh.write("##fileformat=VCFv4.2\n")
        fh.write("##source=genedoc decoy background: heterozygous Phenopacket Store variants from other genes\n")
        fh.write(f"##genedoc_decoys=recessive:{args.n_recessive},dominant:{args.n_dominant},seed:{args.seed},excluded:{','.join(sorted(excluded))}\n")
        fh.write("##reference=GRCh38\n")
        fh.write('##INFO=<ID=DECOY_GENE,Number=1,Type=String,Description="Gene the decoy variant was taken from">\n')
        fh.write('##FORMAT=<ID=GT,Number=1,Type=String,Description="Genotype">\n')
        fh.write("#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tPROBAND\n")
        for gene, v in picks:
            chrom = v["chrom"] if v["chrom"].startswith("chr") else f"chr{v['chrom']}"
            fh.write(f"{chrom}\t{v['pos']}\t.\t{v['ref']}\t{v['alt']}\t60\tPASS\tDECOY_GENE={gene}\tGT\t0/1\n")
    print(f"wrote {len(picks)} decoys ({len(recessive)} AR and {len(dominant)} AD genes available) to {args.out}")


if __name__ == "__main__":
    main()
