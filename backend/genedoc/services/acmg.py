"""Deterministic ACMG/AMP classification from evidence codes.

Uses the Bayesian points system (Tavtigian et al., Hum Mutat 2020), which ClinGen SVI endorses:
  Very strong = 8, Strong = 4, Moderate = 2, Supporting = 1 (benign codes negative).
  >= 10 Pathogenic, 6..9 Likely pathogenic, 0..5 VUS, -1..-6 Likely benign, <= -7 Benign.
BA1 is stand-alone benign.

The LLM proposes codes with evidence; it never chooses the class. This module does.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

STRENGTH_POINTS = {"VeryStrong": 8, "Strong": 4, "Moderate": 2, "Supporting": 1, "StandAlone": 0}

# Default strength of each criterion in the 2015 guideline.
DEFAULT_STRENGTH = {
    "PVS1": "VeryStrong",
    **{f"PS{i}": "Strong" for i in range(1, 5)},
    **{f"PM{i}": "Moderate" for i in range(1, 7)},
    **{f"PP{i}": "Supporting" for i in range(1, 6)},
    "BA1": "StandAlone",
    **{f"BS{i}": "Strong" for i in range(1, 5)},
    **{f"BP{i}": "Supporting" for i in range(1, 8)},
}

# ClinGen SVI recommends PM2 at Supporting strength by default.
SVI_DEFAULT_OVERRIDES = {"PM2": "Supporting"}

# ClinGen SVI retired PP5 and BP6 (reputable source without evidence).
RETIRED = {"PP5", "BP6"}

_CODE_RE = re.compile(r"^(PVS1|PS[1-4]|PM[1-6]|PP[1-5]|BA1|BS[1-4]|BP[1-7])(?:_(VeryStrong|Strong|Moderate|Supporting))?$")


@dataclass
class AppliedCode:
    code: str
    criterion: str
    strength: str
    points: int
    pathogenic: bool


@dataclass
class AcmgResult:
    classification: str
    points: int
    applied: list[AppliedCode]
    warnings: list[str]

    def as_dict(self) -> dict:
        return {
            "classification": self.classification,
            "points": self.points,
            "applied": [a.__dict__ for a in self.applied],
            "warnings": self.warnings,
        }


def parse_code(code: str, use_svi_defaults: bool = True) -> AppliedCode:
    m = _CODE_RE.match(code.strip())
    if not m:
        raise ValueError(f"Unknown ACMG code: {code!r}. Use e.g. PM2_Supporting, PS3_Moderate, PVS1.")
    crit, mod = m.group(1), m.group(2)
    strength = mod or (SVI_DEFAULT_OVERRIDES.get(crit) if use_svi_defaults else None) or DEFAULT_STRENGTH[crit]
    if crit == "BA1":
        strength = "StandAlone"
    pathogenic = crit.startswith("P")
    pts = STRENGTH_POINTS[strength] * (1 if pathogenic else -1)
    return AppliedCode(code=code.strip(), criterion=crit, strength=strength, points=pts, pathogenic=pathogenic)


def classify(codes: list[str], use_svi_defaults: bool = True) -> AcmgResult:
    applied: list[AppliedCode] = []
    warnings: list[str] = []
    seen: set[str] = set()
    for c in codes:
        a = parse_code(c, use_svi_defaults)
        if a.criterion in seen:
            warnings.append(f"{a.criterion} given more than once; only the first is counted.")
            continue
        if a.criterion in RETIRED:
            warnings.append(f"{a.criterion} is retired by ClinGen SVI and is not counted.")
            continue
        seen.add(a.criterion)
        applied.append(a)

    if any(a.criterion == "BA1" for a in applied):
        return AcmgResult("Benign", sum(a.points for a in applied), applied, warnings)

    if "PVS1" in seen and "PM4" in seen:
        warnings.append("PVS1 and PM4 should not both be applied to the same variant.")

    points = sum(a.points for a in applied)
    if points >= 10:
        cls = "Pathogenic"
    elif points >= 6:
        cls = "Likely pathogenic"
    elif points >= 0:
        cls = "Uncertain significance"
    elif points >= -6:
        cls = "Likely benign"
    else:
        cls = "Benign"

    has_p = any(a.pathogenic for a in applied)
    has_b = any(not a.pathogenic for a in applied)
    if has_p and has_b:
        warnings.append("Both pathogenic and benign evidence applied; review conflicting evidence.")
    return AcmgResult(cls, points, applied, warnings)


CLASS_DE = {
    "Pathogenic": "pathogen (Klasse 5)",
    "Likely pathogenic": "wahrscheinlich pathogen (Klasse 4)",
    "Uncertain significance": "Variante unklarer Signifikanz (Klasse 3)",
    "Likely benign": "wahrscheinlich benigne (Klasse 2)",
    "Benign": "benigne (Klasse 1)",
}
