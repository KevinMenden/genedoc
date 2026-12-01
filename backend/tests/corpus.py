"""Helpers for the public test corpus in demo/cases (shared by the corpus tests)."""

import json
import re
from pathlib import Path

DEMO = Path(__file__).resolve().parents[1] / "demo"
CASES_DIR = DEMO / "cases"
CASE_FILES = sorted(CASES_DIR.glob("*.case.json"))
CASE_IDS = [p.name.removesuffix(".case.json") for p in CASE_FILES]

NEGATION = re.compile(
    r"\b(kein|keine|keiner|keinen|keinem|nicht|ohne|weder|Normbereich|normal|unauffällig|regelrecht|negativ|"
    r"seitengleich|ausgeschlossen)", re.I)


def load_meta(case_id: str) -> dict:
    return json.loads((CASES_DIR / f"{case_id}.case.json").read_text())


def background_path(meta: dict) -> Path:
    return (CASES_DIR / meta["background"]).resolve()


def decoy_genes(meta: dict) -> dict[str, str]:
    """'chrom pos' (no 'chr') -> decoy gene symbol, from the DECOY_GENE INFO field of the background VCF."""
    return {
        f"{m.group(1).removeprefix('chr')} {m.group(2)}": m.group(3)
        for m in re.finditer(r"^(chr\w+)\t(\d+)\t.*DECOY_GENE=(\w+)", background_path(meta).read_text(), re.M)
    }
