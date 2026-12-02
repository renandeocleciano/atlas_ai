from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from atlas.application.investigations import start_investigation
from atlas.domain.investigation import WorkflowVariant
from atlas.infrastructure.orm import InvestigationJobRow, InvestigationRow
from atlas.infrastructure.repositories import queries
from atlas_api.deps import db_session, get_container, require_write_token
from atlas_api.schemas import (
    EvidenceOut,
    InvestigationDetail,
    InvestigationSummary,
    Page,
    StartInvestigation,
    TraceEventOut,
)

router = APIRouter(prefix="/api/v1/investigations", tags=["investigations"])

MULTI_AGENT_TOPOLOGY: dict[str, list[Any]] = {
    "nodes": [
        "intake",
        "plan",
        "telemetry",
        "transaction",
        "retrieval",
        "consolidate",
        "validate",
        "report",
    ],
    "edges": [
        ("intake", "plan"),
        ("plan", "telemetry"),
        ("plan", "transaction"),
        ("plan", "retrieval"),
        ("telemetry", "consolidate"),
        ("transaction", "consolidate"),
        ("retrieval", "consolidate"),
        ("consolidate", "plan"),
        ("consolidate", "validate"),
        ("validate", "report"),
    ],
}
SINGLE_AGENT_TOPOLOGY: dict[str, list[Any]] = {
    "nodes": ["intake", "single_agent", "report"],
    "edges": [("intake", "single_agent"), ("single_agent", "report")],
}


def _get(session: Session, investigation_id: str) -> InvestigationRow:
    row = session.get(InvestigationRow, investigation_id)
    if row is None:
        raise KeyError(f"investigation {investigation_id} not found")
    return row


@router.post(
    "",
    response_model=InvestigationSummary,
    status_code=202,
    dependencies=[Depends(require_write_token)],
)
def create(body: StartInvestigation, session: Session = Depends(db_session)) -> dict[str, Any]:
    """Enqueue an investigation. The worker picks it up; poll the detail endpoint for progress."""
    container = get_container()
    row = start_investigation(
        container.investigations,
        container.reader,
        container.settings,
        incident_ref=body.incident_id,
        variant=body.variant,
        requested_by=body.requested_by,
        budget_overrides=body.budget.model_dump() if body.budget else None,
    )
    return queries.investigation_summary(_get(session, row.id))


@router.get("", response_model=Page[InvestigationSummary])
def list_investigations(
    incident_id: str | None = None,
    status: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: Session = Depends(db_session),
) -> dict[str, Any]:
    items, total = queries.list_investigations(
        session, incident_id=incident_id, status=status, limit=limit, offset=offset
    )
    return {"items": items, "total": total, "limit": limit, "offset": offset}


@router.get("/{investigation_id}", response_model=InvestigationDetail)
def detail(investigation_id: str, session: Session = Depends(db_session)) -> dict[str, Any]:
    row = _get(session, investigation_id)
    job = session.scalars(
        select(InvestigationJobRow).where(InvestigationJobRow.investigation_id == investigation_id)
    ).first()
    return {
        **queries.investigation_summary(row),
        "report": row.report,
        "active_models": row.active_models,
        "budget": row.budget,
        "correlation_id": row.correlation_id,
        "job": None
        if job is None
        else {
            "status": job.status,
            "attempts": job.attempts,
            "max_attempts": job.max_attempts,
            "lease_owner": job.lease_owner,
            "lease_expires_at": job.lease_expires_at,
            "last_error": job.last_error,
        },
    }


@router.post("/{investigation_id}/cancel", dependencies=[Depends(require_write_token)])
def cancel(investigation_id: str) -> dict[str, Any]:
    accepted = get_container().investigations.request_cancel(investigation_id)
    return {"investigation_id": investigation_id, "cancel_requested": accepted}


@router.get("/{investigation_id}/report")
def report(investigation_id: str, session: Session = Depends(db_session)) -> dict[str, Any]:
    row = _get(session, investigation_id)
    if row.report is None:
        raise KeyError(f"investigation {investigation_id} has no report yet (status {row.status})")
    return row.report


@router.get("/{investigation_id}/trace", response_model=list[TraceEventOut])
def trace(
    investigation_id: str,
    after_seq: int = Query(default=0, ge=0),
    limit: int = Query(default=500, ge=1, le=2000),
    session: Session = Depends(db_session),
) -> list[dict[str, Any]]:
    """Trace events in order. Poll with ``after_seq`` set to the last ``seq`` seen."""
    _get(session, investigation_id)
    return queries.trace_events(session, investigation_id, after_seq, limit)


@router.get("/{investigation_id}/evidence", response_model=Page[EvidenceOut])
def evidence(
    investigation_id: str,
    kind: str | None = None,
    ids: list[str] | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    session: Session = Depends(db_session),
) -> dict[str, Any]:
    _get(session, investigation_id)
    if ids:
        items = queries.evidence_by_ids(session, investigation_id, ids[:200])
        return {"items": items, "total": len(items), "limit": len(items), "offset": 0}
    items, total = queries.evidence(session, investigation_id, kind, limit, offset)
    return {"items": items, "total": total, "limit": limit, "offset": offset}


@router.get("/{investigation_id}/graph")
def graph(investigation_id: str, session: Session = Depends(db_session)) -> dict[str, Any]:
    """Workflow topology for the variant, annotated with real execution state from the trace."""
    row = _get(session, investigation_id)
    single = WorkflowVariant(row.variant) in {
        WorkflowVariant.SINGLE_AGENT,
        WorkflowVariant.SINGLE_AGENT_RAG,
    }
    topology = SINGLE_AGENT_TOPOLOGY if single else MULTI_AGENT_TOPOLOGY
    nodes = list(topology["nodes"])
    if WorkflowVariant(row.variant) is WorkflowVariant.MULTI_AGENT_NO_VALIDATION:
        nodes.remove("validate")
    events = queries.trace_events(session, investigation_id, 0, 5000)
    state: dict[str, dict[str, Any]] = {
        n: {
            "id": n,
            "status": "pending",
            "runs": 0,
            "duration_ms": 0.0,
            "model_calls": 0,
            "tool_calls": 0,
            "tokens": 0,
            "errors": 0,
        }
        for n in nodes
    }
    for e in events:
        node = e["node"]
        if e["event_type"] == "tool_call" and e["agent"] in state:
            state[e["agent"]]["tool_calls"] += 1
        if node not in state:
            continue
        s = state[node]
        if e["event_type"] == "node_started":
            s["status"] = "running"
        elif e["event_type"] == "node_completed":
            s["status"], s["runs"] = "completed", s["runs"] + 1
            s["duration_ms"] += e["duration_ms"] or 0
        elif e["event_type"] == "node_failed":
            s["status"], s["errors"] = "failed", s["errors"] + 1
        elif e["event_type"] == "model_call":
            s["model_calls"] += 1
            s["tokens"] += (e["input_tokens"] or 0) + (e["output_tokens"] or 0)
    edges = [
        {"source": a, "target": b, "loop": (a, b) == ("consolidate", "plan")}
        for a, b in topology["edges"]
        if a in state and b in state
    ]
    return {
        "variant": row.variant,
        "status": row.status,
        "nodes": list(state.values()),
        "edges": edges,
    }


@router.get("/{investigation_id}/metrics")
def metrics(investigation_id: str, session: Session = Depends(db_session)) -> dict[str, Any]:
    _get(session, investigation_id)
    return {
        "nodes": queries.node_stats(session, investigation_id),
        "models": queries.model_usage(session, investigation_id),
    }
