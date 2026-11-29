"""Shared state between the agent and the CopilotKit frontend (AG-UI STATE_SNAPSHOT events).

The database stays the source of truth. The state is a read model of one case that the server pushes to
the UI after every tool that changes something, so the phenotype list, candidate table and report draft
update live while the agent works.
"""

from __future__ import annotations

from typing import Any

from ag_ui.core import EventType, StateSnapshotEvent
from pydantic import BaseModel, Field

from .. import cases


class CaseState(BaseModel):
    case_id: str = ""
    hpo_terms: list[dict[str, Any]] = Field(default_factory=list)
    candidates: list[dict[str, Any]] = Field(default_factory=list)
    report: list[dict[str, Any]] = Field(default_factory=list)
    variant_counts: dict[str, int] = Field(default_factory=dict)
    version: int = 0  # bumps on every snapshot so the UI can refetch derived data (variant table)


_versions: dict[str, int] = {}


def build_state(case_id: str) -> CaseState:
    variants = cases.list_variants(case_id)
    _versions[case_id] = _versions.get(case_id, 0) + 1
    return CaseState(
        case_id=case_id,
        hpo_terms=cases.list_hpo(case_id),
        candidates=cases.list_candidates(case_id),
        report=cases.get_report(case_id)["sections"],
        variant_counts={"total": len(variants), "annotated": sum(1 for v in variants if v.get("annotation"))},
        version=_versions[case_id],
    )


def snapshot_event(case_id: str) -> StateSnapshotEvent:
    return StateSnapshotEvent(type=EventType.STATE_SNAPSHOT, snapshot=build_state(case_id).model_dump(mode="json"))
