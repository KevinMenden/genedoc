"""Case data access shared by the HTTP API and the agent tools."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from . import db
from .services import acmg, vcf as vcf_svc


def get_case(case_id: str) -> dict[str, Any] | None:
    with db.tx() as c:
        return db.row_to_dict(c.execute("SELECT * FROM cases WHERE id=?", (case_id,)).fetchone(), ("ground_truth",))


def list_cases() -> list[dict[str, Any]]:
    with db.tx() as c:
        rows = c.execute(
            "SELECT id, title, source, status, updated_at, "
            "(SELECT COUNT(*) FROM variants v WHERE v.case_id=cases.id) AS n_variants, "
            "(SELECT COUNT(*) FROM hpo_terms h WHERE h.case_id=cases.id AND h.status='confirmed') AS n_hpo "
            "FROM cases ORDER BY updated_at DESC"
        ).fetchall()
    return [dict(r) for r in rows]


def create_case(title: str, clinical_text: str = "", sex: str | None = None, age: str | None = None,
                family_history: str = "", source: str = "manual", ground_truth: Any = None) -> dict[str, Any]:
    cid = db.new_id()
    ts = db.now()
    with db.tx() as c:
        c.execute(
            "INSERT INTO cases (id,title,clinical_text,sex,age,family_history,source,ground_truth,created_at,updated_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            (cid, title, clinical_text, sex, age, family_history, source,
             json.dumps(ground_truth) if ground_truth else None, ts, ts),
        )
    return get_case(cid)  # type: ignore[return-value]


def update_case(case_id: str, **fields: Any) -> None:
    allowed = {"title", "clinical_text", "sex", "age", "family_history", "status", "vcf_path"}
    sets = {k: v for k, v in fields.items() if k in allowed}
    if not sets:
        return
    sets["updated_at"] = db.now()
    with db.tx() as c:
        c.execute(f"UPDATE cases SET {', '.join(f'{k}=?' for k in sets)} WHERE id=?", (*sets.values(), case_id))


def delete_case(case_id: str) -> None:
    with db.tx() as c:
        c.execute("DELETE FROM cases WHERE id=?", (case_id,))


# ---------- phenotype ----------

def list_hpo(case_id: str) -> list[dict[str, Any]]:
    with db.tx() as c:
        return [dict(r) for r in c.execute("SELECT * FROM hpo_terms WHERE case_id=? ORDER BY status, label", (case_id,))]


def upsert_hpo(case_id: str, hpo_id: str, label: str, status: str, source: str,
               evidence: str | None = None, label_de: str | None = None, excluded: bool = False) -> None:
    with db.tx() as c:
        c.execute(
            "INSERT INTO hpo_terms (case_id,hpo_id,label,label_de,status,excluded,evidence,source) VALUES (?,?,?,?,?,?,?,?) "
            "ON CONFLICT(case_id,hpo_id) DO UPDATE SET status=excluded.status, excluded=excluded.excluded, "
            "evidence=COALESCE(excluded.evidence, hpo_terms.evidence), source=excluded.source",
            (case_id, hpo_id, label, label_de, status, int(excluded), evidence, source),
        )


def delete_hpo(case_id: str, hpo_id: str) -> None:
    with db.tx() as c:
        c.execute("DELETE FROM hpo_terms WHERE case_id=? AND hpo_id=?", (case_id, hpo_id))


def confirmed_hpo_ids(case_id: str) -> list[str]:
    return [t["hpo_id"] for t in list_hpo(case_id) if t["status"] == "confirmed" and not t["excluded"]]


# ---------- variants ----------

def import_vcf(case_id: str, path: Path) -> int:
    rows = [
        (case_id, v.variant_id, v.chrom, v.pos, v.ref, v.alt, v.genotype, v.zygosity, v.qual, v.filter, v.gene_hint)
        for v in vcf_svc.parse_vcf(path)
    ]
    with db.tx() as c:
        c.execute("DELETE FROM variants WHERE case_id=?", (case_id,))
        c.executemany(
            "INSERT OR IGNORE INTO variants (case_id,variant_id,chrom,pos,ref,alt,genotype,zygosity,qual,filter,gene)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            rows,
        )
    update_case(case_id, vcf_path=str(path))
    return len(rows)


def list_variants(case_id: str) -> list[dict[str, Any]]:
    with db.tx() as c:
        rows = c.execute("SELECT * FROM variants WHERE case_id=? ORDER BY chrom, pos", (case_id,)).fetchall()
    return [db.row_to_dict(r, ("annotation",)) for r in rows]  # type: ignore[misc]


def set_variant_annotation(case_id: str, variant_id: str, annotation: dict[str, Any]) -> None:
    with db.tx() as c:
        c.execute(
            "UPDATE variants SET annotation=?, gene=COALESCE(?, gene) WHERE case_id=? AND variant_id=?",
            (json.dumps(annotation), annotation.get("gene"), case_id, variant_id),
        )


# ---------- candidates ----------

def list_candidates(case_id: str) -> list[dict[str, Any]]:
    with db.tx() as c:
        rows = c.execute("SELECT * FROM candidates WHERE case_id=? ORDER BY rank", (case_id,)).fetchall()
    return [db.row_to_dict(r, ("data",)) for r in rows]  # type: ignore[misc]


def replace_candidates(case_id: str, candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Store agent-proposed candidates. The ACMG class is computed here, never taken from the agent."""
    stored = []
    with db.tx() as c:
        c.execute("DELETE FROM candidates WHERE case_id=? AND doctor_status='pending'", (case_id,))
        for i, cand in enumerate(candidates, start=1):
            codes = [e["code"] for e in cand.get("acmg_evidence", [])]
            res = acmg.classify(codes)
            cand = {**cand, "acmg": res.as_dict()}
            cid = db.new_id()
            c.execute(
                "INSERT INTO candidates (id,case_id,rank,variant_id,gene,data,acmg_class,acmg_points,created_at)"
                " VALUES (?,?,?,?,?,?,?,?,?)",
                (cid, case_id, i, cand["variant_id"], cand["gene"], json.dumps(cand, ensure_ascii=False),
                 res.classification, res.points, db.now()),
            )
            stored.append({"id": cid, "rank": i, "gene": cand["gene"], "variant_id": cand["variant_id"],
                           "acmg_class": res.classification, "acmg_points": res.points, "warnings": res.warnings})
    return stored


def review_candidate(case_id: str, cand_id: str, status: str, note: str | None) -> None:
    with db.tx() as c:
        c.execute("UPDATE candidates SET doctor_status=?, doctor_note=? WHERE id=? AND case_id=?",
                  (status, note, cand_id, case_id))
    db.audit(case_id, "doctor", f"candidate_{status}", {"candidate_id": cand_id, "note": note})


# ---------- report ----------

DEFAULT_SECTIONS = [
    ("indikation", "Indikation / Fragestellung"),
    ("klinik", "Klinische Angaben"),
    ("methode", "Methode"),
    ("befund", "Befund"),
    ("beurteilung", "Beurteilung"),
    ("empfehlung", "Empfehlung"),
]


def get_report(case_id: str) -> dict[str, Any]:
    """The report as last saved, plus `agent_sections`: the agent's last draft (for "restore")."""
    with db.tx() as c:
        r = db.row_to_dict(c.execute("SELECT * FROM reports WHERE case_id=?", (case_id,)).fetchone(),
                           ("sections", "agent_sections"))
    if r:
        r["agent_sections"] = r.get("agent_sections") or []
        return r
    return {"case_id": case_id, "author": "none", "updated_at": None, "agent_sections": [],
            "sections": [{"key": k, "title": t, "content": ""} for k, t in DEFAULT_SECTIONS]}


def save_report(case_id: str, sections: list[dict[str, Any]], author: str) -> None:
    """Save all sections. The audit entry lists the sections whose text changed. Agent saves also become the
    draft the doctor can restore."""
    before = {s["key"]: s["content"] for s in get_report(case_id)["sections"]}
    changed = [s["key"] for s in sections if before.get(s["key"], "") != s["content"]]
    sections_json = json.dumps(sections, ensure_ascii=False)
    with db.tx() as c:
        c.execute(
            "INSERT INTO reports (case_id,sections,author,updated_at,agent_sections) VALUES (?,?,?,?,?) "
            "ON CONFLICT(case_id) DO UPDATE SET sections=excluded.sections, author=excluded.author, "
            "updated_at=excluded.updated_at, agent_sections=COALESCE(excluded.agent_sections, reports.agent_sections)",
            (case_id, sections_json, author, db.now(), sections_json if author == "agent" else None),
        )
    db.audit(case_id, author, "report_saved", {"changed_sections": changed})


# ---------- runs ----------

def create_run(case_id: str, kind: str, prompt: str, model: str) -> str:
    rid = db.new_id()
    with db.tx() as c:
        c.execute("INSERT INTO runs (id,case_id,kind,prompt,model,started_at) VALUES (?,?,?,?,?,?)",
                  (rid, case_id, kind, prompt, model, db.now()))
    return rid


def finish_run(run_id: str, messages: list[dict], status: str, cost: float | None, usage: dict | None = None) -> None:
    """Store the full Pydantic AI message history of a run, for audit and evaluation."""
    with db.tx() as c:
        c.execute("UPDATE runs SET events=?, status=?, cost_usd=?, usage=?, finished_at=? WHERE id=?",
                  (json.dumps(messages, ensure_ascii=False), status, cost, json.dumps(usage), db.now(), run_id))


def list_runs(case_id: str) -> list[dict[str, Any]]:
    with db.tx() as c:
        rows = c.execute("SELECT * FROM runs WHERE case_id=? ORDER BY started_at", (case_id,)).fetchall()
    return [db.row_to_dict(r, ("events", "usage")) for r in rows]  # type: ignore[misc]
