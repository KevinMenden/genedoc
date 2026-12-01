"""SQLite storage. Plain sqlite3 with JSON columns: simple to inspect and to throw away.

Tables
- cases: one patient case (synthetic or public), its clinical text and agent session
- hpo_terms: phenotype terms per case, proposed by the agent or entered by the doctor
- variants: variants parsed from the case VCF, with cached annotation
- candidates: candidate variants the agent proposed, with ACMG evidence and computed class
- reports: one German draft report per case, as named sections
- runs: every agent run with its full message history and token usage (for audit and evaluation)
- audit: every doctor decision (accept / edit / reject) for evaluation
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator

from .config import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS cases (
  id TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  clinical_text TEXT NOT NULL DEFAULT '',
  sex TEXT,
  age TEXT,
  family_history TEXT NOT NULL DEFAULT '',
  vcf_path TEXT,
  source TEXT,               -- e.g. 'phenopacket:PMID_123_patient1', 'manual', 'demo'
  ground_truth TEXT,         -- JSON, known diagnosis for benchmark cases; never shown to the agent
  status TEXT NOT NULL DEFAULT 'new',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS hpo_terms (
  case_id TEXT NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
  hpo_id TEXT NOT NULL,
  label TEXT NOT NULL,
  label_de TEXT,
  status TEXT NOT NULL,      -- proposed | confirmed | excluded
  excluded INTEGER NOT NULL DEFAULT 0,  -- 1 = phenotype explicitly absent in the patient
  evidence TEXT,             -- quote from the letter that supports the term
  source TEXT NOT NULL,      -- agent | doctor | import
  PRIMARY KEY (case_id, hpo_id)
);
CREATE TABLE IF NOT EXISTS variants (
  case_id TEXT NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
  variant_id TEXT NOT NULL,  -- chrom-pos-ref-alt, GRCh38, no 'chr'
  chrom TEXT NOT NULL, pos INTEGER NOT NULL, ref TEXT NOT NULL, alt TEXT NOT NULL,
  genotype TEXT, zygosity TEXT, qual REAL, filter TEXT,
  gene TEXT,
  annotation TEXT,           -- JSON summary from VEP, gnomAD, ClinVar
  PRIMARY KEY (case_id, variant_id)
);
CREATE TABLE IF NOT EXISTS candidates (
  id TEXT PRIMARY KEY,
  case_id TEXT NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
  rank INTEGER NOT NULL,
  variant_id TEXT NOT NULL,
  gene TEXT NOT NULL,
  data TEXT NOT NULL,        -- JSON: hgvs, disease, inheritance, fit, evidence codes, citations
  acmg_class TEXT NOT NULL,
  acmg_points INTEGER NOT NULL,
  doctor_status TEXT NOT NULL DEFAULT 'pending',  -- pending | accepted | rejected
  doctor_note TEXT,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS reports (
  case_id TEXT PRIMARY KEY REFERENCES cases(id) ON DELETE CASCADE,
  sections TEXT NOT NULL,    -- JSON list of {key, title, content}
  author TEXT NOT NULL,      -- agent | doctor (last writer)
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS runs (
  id TEXT PRIMARY KEY,
  case_id TEXT NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
  kind TEXT NOT NULL,        -- agui
  prompt TEXT NOT NULL,
  model TEXT NOT NULL,
  events TEXT NOT NULL DEFAULT '[]',   -- full Pydantic AI message history of the run
  cost_usd REAL,
  usage TEXT,
  status TEXT NOT NULL DEFAULT 'running',
  started_at TEXT NOT NULL,
  finished_at TEXT
);
CREATE TABLE IF NOT EXISTS audit (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  case_id TEXT NOT NULL,
  actor TEXT NOT NULL,       -- doctor | agent
  action TEXT NOT NULL,
  payload TEXT NOT NULL,
  at TEXT NOT NULL
);
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def new_id() -> str:
    return uuid.uuid4().hex[:12]


def connect() -> sqlite3.Connection:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(settings.db_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


@contextmanager
def tx() -> Iterator[sqlite3.Connection]:
    conn = connect()
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


# Columns added after the first schema; added in place to existing databases.
MIGRATIONS = [
    ("reports", "agent_sections", "TEXT"),  # the agent's last draft, so the doctor can restore it
]


def init_db() -> None:
    with tx() as conn:
        conn.executescript(SCHEMA)
        for table, column, decl in MIGRATIONS:
            if column not in {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")


def row_to_dict(row: sqlite3.Row | None, json_fields: tuple[str, ...] = ()) -> dict[str, Any] | None:
    if row is None:
        return None
    d = dict(row)
    for f in json_fields:
        if d.get(f):
            d[f] = json.loads(d[f])
    return d


def audit(case_id: str, actor: str, action: str, payload: Any) -> None:
    with tx() as conn:
        conn.execute(
            "INSERT INTO audit (case_id, actor, action, payload, at) VALUES (?,?,?,?,?)",
            (case_id, actor, action, json.dumps(payload, ensure_ascii=False), now()),
        )
