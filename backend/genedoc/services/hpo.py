"""Local Human Phenotype Ontology: term lookup, search (English and German), and
phenotype-to-gene similarity.

Files (downloaded by scripts/fetch_reference_data.sh into data/reference/):
- hp.json                  ontology
- genes_to_phenotype.txt   gene -> HPO annotations (via diseases)
- phenotype.hpoa           disease -> HPO annotations
- hp-de.babelon.tsv        German labels (optional)

Everything is local and deterministic, so the agent can never emit an HPO ID that does not exist:
every ID it proposes is validated here.
"""

from __future__ import annotations

import csv
import json
import math
import re
from collections import defaultdict
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from ..config import settings

ROOT = "HP:0000001"
PHENOTYPIC_ABNORMALITY = "HP:0000118"


@dataclass
class Term:
    id: str
    label: str
    definition: str = ""
    synonyms: list[str] = field(default_factory=list)
    label_de: str | None = None
    parents: list[str] = field(default_factory=list)


def _curie(iri: str) -> str | None:
    m = re.search(r"HP_(\d{7})$", iri)
    return f"HP:{m.group(1)}" if m else None


def _tokens(s: str) -> list[str]:
    return re.findall(r"[a-zäöüß0-9]+", s.lower())


def _near(q: str, label: str) -> bool:
    """Query word q partly matches a label word: q is the start of it ("thor" → "thoracic"), or it is q with an
    inflection ending of up to two letters ("earlobes", "Ohrläppchens", "großen" → "earlobe", ..., "groß")."""
    if len(q) <= 3:
        return False
    return label.startswith(q) or (len(label) > 3 and q.startswith(label) and len(q) - len(label) <= 2)


class HpoIndex:
    def __init__(self, ref_dir: Path):
        self.ref_dir = ref_dir
        self.terms: dict[str, Term] = {}
        self.alt_ids: dict[str, str] = {}
        self.children: dict[str, list[str]] = defaultdict(list)
        self._ancestors: dict[str, frozenset[str]] = {}
        self.gene_terms: dict[str, set[str]] = defaultdict(set)
        self.gene_diseases: dict[str, set[str]] = defaultdict(set)
        self.disease_names: dict[str, str] = {}
        self.disease_terms: dict[str, set[str]] = defaultdict(set)
        self.ic: dict[str, float] = {}
        self._load()

    # ---------- loading ----------
    def _load(self) -> None:
        hp = json.loads((self.ref_dir / "hp.json").read_text())
        graph = hp["graphs"][0]
        for node in graph["nodes"]:
            cid = _curie(node.get("id", ""))
            if not cid or node.get("type") != "CLASS" or not node.get("lbl"):
                continue
            meta = node.get("meta", {})
            if meta.get("deprecated"):
                continue
            t = Term(
                id=cid,
                label=node["lbl"],
                definition=(meta.get("definition") or {}).get("val", ""),
                synonyms=[s["val"] for s in meta.get("synonyms", [])],
            )
            for bpv in meta.get("basicPropertyValues", []):
                if bpv.get("pred", "").endswith("hasAlternativeId"):
                    self.alt_ids[bpv["val"]] = cid
            self.terms[cid] = t
        for e in graph["edges"]:
            if e.get("pred") != "is_a":
                continue
            s, o = _curie(e["sub"]), _curie(e["obj"])
            if s in self.terms and o in self.terms:
                self.terms[s].parents.append(o)
                self.children[o].append(s)

        de = self.ref_dir / "hp-de.babelon.tsv"
        if de.exists():
            with de.open() as fh:
                for row in csv.DictReader(fh, delimiter="\t"):
                    if row.get("predicate_id") == "rdfs:label" and row.get("subject_id") in self.terms:
                        self.terms[row["subject_id"]].label_de = row["translation_value"]

        g2p = self.ref_dir / "genes_to_phenotype.txt"
        if g2p.exists():
            with g2p.open() as fh:
                for row in csv.DictReader(fh, delimiter="\t"):
                    hid = self.resolve(row["hpo_id"])
                    if hid:
                        self.gene_terms[row["gene_symbol"]].add(hid)
                        self.gene_diseases[row["gene_symbol"]].add(row["disease_id"])

        hpoa = self.ref_dir / "phenotype.hpoa"
        if hpoa.exists():
            with hpoa.open() as fh:
                lines = (l for l in fh if not l.startswith("#"))
                for row in csv.DictReader(lines, delimiter="\t"):
                    if row.get("aspect") != "P" or row.get("qualifier") == "NOT":
                        continue
                    hid = self.resolve(row["hpo_id"])
                    if hid:
                        self.disease_terms[row["database_id"]].add(hid)
                        self.disease_names[row["database_id"]] = row["disease_name"]

        # Information content from disease annotation frequency (annotations propagate to ancestors).
        counts: dict[str, int] = defaultdict(int)
        for terms in self.disease_terms.values():
            for a in set().union(*(self.ancestors(t) for t in terms)) if terms else ():
                counts[a] += 1
        n = max(len(self.disease_terms), 1)
        for tid in self.terms:
            self.ic[tid] = -math.log((counts.get(tid, 0) + 1) / (n + 1))

    # ---------- lookup ----------
    def resolve(self, hpo_id: str) -> str | None:
        if hpo_id in self.terms:
            return hpo_id
        return self.alt_ids.get(hpo_id)

    def get(self, hpo_id: str) -> Term | None:
        rid = self.resolve(hpo_id)
        return self.terms.get(rid) if rid else None

    def ancestors(self, hpo_id: str) -> frozenset[str]:
        if hpo_id in self._ancestors:
            return self._ancestors[hpo_id]
        out = {hpo_id}
        stack = list(self.terms[hpo_id].parents) if hpo_id in self.terms else []
        while stack:
            p = stack.pop()
            if p not in out:
                out.add(p)
                stack.extend(self.terms[p].parents)
        fs = frozenset(out)
        self._ancestors[hpo_id] = fs
        return fs

    def search(self, query: str, limit: int = 10) -> list[Term]:
        """Token-overlap search over English labels, synonyms and German labels."""
        q = query.strip()
        if re.fullmatch(r"HP:\d{7}", q):
            t = self.get(q)
            return [t] if t else []
        qt = set(_tokens(q))
        if not qt:
            return []
        scored: list[tuple[float, Term]] = []
        ql = q.lower()
        for t in self.terms.values():
            if PHENOTYPIC_ABNORMALITY not in self.ancestors(t.id):
                continue
            best = 0.0
            for name, weight in [(t.label, 1.0), (t.label_de or "", 1.0)] + [(s, 0.9) for s in t.synonyms]:
                if not name:
                    continue
                nl = name.lower()
                if nl == ql:
                    best = max(best, 3.0 * weight)
                    continue
                nt = set(_tokens(nl))
                if not nt:
                    continue
                overlap = len(qt & nt)
                prefix = sum(1 for a in qt for b in nt if a != b and _near(a, b))
                if overlap or prefix:
                    score = (overlap + 0.5 * prefix) / len(qt) - 0.02 * max(len(nt) - len(qt), 0)
                    best = max(best, score * weight)
            if best > 0.3:
                scored.append((best, t))
        scored.sort(key=lambda x: (-x[0], len(x[1].label)))
        return [t for _, t in scored[:limit]]

    # ---------- phenotype similarity ----------
    def _similarity(self, patient: list[str], annotated: set[str]) -> float:
        """Resnik best-match average of patient terms against an annotation set."""
        if not patient or not annotated:
            return 0.0
        closure: set[str] = set()
        for a in annotated:
            closure |= self.ancestors(a)
        total = 0.0
        for p in patient:
            common = self.ancestors(p) & closure
            total += max((self.ic.get(c, 0.0) for c in common), default=0.0)
        return total / len(patient)

    def rank_genes(self, patient_terms: list[str], genes: list[str] | None = None, limit: int = 25) -> list[dict]:
        patient = [r for r in (self.resolve(t) for t in patient_terms) if r]
        pool = genes if genes is not None else list(self.gene_terms)
        scored = []
        for g in pool:
            s = self._similarity(patient, self.gene_terms.get(g, set()))
            if s > 0:
                scored.append({"gene": g, "score": round(s, 3), "diseases": sorted(self.gene_diseases.get(g, []))[:5]})
        scored.sort(key=lambda x: -x["score"])
        return scored[:limit]

    def gene_disease_profile(self, gene: str, patient_terms: list[str]) -> list[dict]:
        """For each disease linked to the gene: name, phenotype match, matched and unmatched terms."""
        patient = [r for r in (self.resolve(t) for t in patient_terms) if r]
        out = []
        for d in sorted(self.gene_diseases.get(gene, [])):
            dterms = self.disease_terms.get(d, set())
            closure = set().union(*(self.ancestors(t) for t in dterms)) if dterms else set()
            matched = [p for p in patient if p in closure]
            out.append({
                "disease_id": d,
                "name": self.disease_names.get(d, d),
                "similarity": round(self._similarity(patient, dterms), 3),
                "patient_terms_explained": [self.terms[m].label for m in matched],
                "patient_terms_unexplained": [self.terms[p].label for p in patient if p not in matched],
                "n_disease_terms": len(dterms),
            })
        out.sort(key=lambda x: -x["similarity"])
        return out


@lru_cache(maxsize=1)
def get_index() -> HpoIndex:
    ref = settings.reference_dir
    if not (ref / "hp.json").exists():
        raise RuntimeError(
            f"HPO reference data not found in {ref}. Run scripts/fetch_reference_data.sh first."
        )
    return HpoIndex(ref)
