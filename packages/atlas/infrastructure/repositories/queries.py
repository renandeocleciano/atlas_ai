"""Read-side queries for the API (dashboards, explorers). No business rules here."""

from __future__ import annotations

from typing import Any

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from atlas.infrastructure.orm import (
    DomainEventRow,
    EvaluationRunRow,
    EvidenceItemRow,
    IncidentRow,
    InvestigationRow,
    LedgerEntryRow,
    LogEntryRow,
    MetricSampleRow,
    ModelRegistryRow,
    PaymentTransactionRow,
    StateSnapshotRow,
    TraceEventRow,
    TraceSpanRow,
)

RECORD_SOURCES: dict[str, Any] = {
    "logs": (LogEntryRow, LogEntryRow.ts),
    "spans": (TraceSpanRow, TraceSpanRow.start_ts),
    "metrics": (MetricSampleRow, MetricSampleRow.ts),
    "payments": (PaymentTransactionRow, PaymentTransactionRow.created_at),
    "ledger": (LedgerEntryRow, LedgerEntryRow.posted_at),
    "events": (DomainEventRow, DomainEventRow.aggregate_id),
    "snapshots": (StateSnapshotRow, StateSnapshotRow.observed_at),
}


def _row(obj: Any, exclude: set[str] | None = None) -> dict[str, Any]:
    exclude = exclude or set()
    out = {}
    for column in obj.__table__.columns:
        key = column.key
        attr = "metadata_" if key == "metadata" else key
        if key in exclude or not hasattr(obj, attr):
            continue
        out[key] = getattr(obj, attr)
    return out


def investigation_summary(row: InvestigationRow) -> dict[str, Any]:
    report = row.report or {}
    top = (report.get("hypotheses") or [None])[0]
    return {
        "id": row.id,
        "incident_id": row.incident_id,
        "status": row.status,
        "variant": row.variant,
        "mode": row.mode,
        "requested_by": row.requested_by,
        "created_at": row.created_at,
        "started_at": row.started_at,
        "completed_at": row.completed_at,
        "error": row.error,
        "total_tokens": row.total_tokens,
        "total_cost_usd": row.total_cost_usd,
        "cancel_requested": row.cancel_requested,
        "duration_s": (row.completed_at - row.started_at).total_seconds()
        if row.completed_at and row.started_at
        else None,
        "top_hypothesis": {
            "code": top["code"],
            "confidence": top["confidence"],
            "category": top.get("category"),
        }
        if top
        else None,
        "insufficient_evidence": report.get("insufficient_evidence"),
        "is_partial": report.get("is_partial"),
    }


def list_incidents(s: Session) -> list[dict[str, Any]]:
    counts = dict(
        s.execute(
            select(InvestigationRow.incident_id, func.count()).group_by(
                InvestigationRow.incident_id
            )
        ).all()
    )
    return [
        {**_row(r), "investigation_count": counts.get(r.id, 0)}
        for r in s.scalars(select(IncidentRow).order_by(IncidentRow.reported_at.desc()))
    ]


def incident_records(
    s: Session, incident_id: str, source: str, limit: int, offset: int
) -> tuple[list[dict[str, Any]], int]:
    model, order = RECORD_SOURCES[source]
    base: Select[Any] = select(model).where(model.incident_id == incident_id)
    total = s.scalar(select(func.count()).select_from(base.subquery())) or 0
    rows = s.scalars(base.order_by(order, model.id).limit(limit).offset(offset))
    return [_row(r, {"incident_id"}) for r in rows], int(total)


def list_investigations(
    s: Session, *, incident_id: str | None, status: str | None, limit: int, offset: int
) -> tuple[list[dict[str, Any]], int]:
    q: Select[Any] = select(InvestigationRow)
    if incident_id:
        q = q.where(InvestigationRow.incident_id == incident_id)
    if status:
        q = q.where(InvestigationRow.status == status)
    total = s.scalar(select(func.count()).select_from(q.subquery())) or 0
    rows = s.scalars(q.order_by(InvestigationRow.created_at.desc()).limit(limit).offset(offset))
    return [investigation_summary(r) for r in rows], int(total)


def trace_events(
    s: Session, investigation_id: str, after_seq: int, limit: int
) -> list[dict[str, Any]]:
    rows = s.scalars(
        select(TraceEventRow)
        .where(TraceEventRow.investigation_id == investigation_id, TraceEventRow.seq > after_seq)
        .order_by(TraceEventRow.seq)
        .limit(limit)
    )
    return [_row(r) for r in rows]


def evidence(
    s: Session, investigation_id: str, kind: str | None, limit: int, offset: int
) -> tuple[list[dict[str, Any]], int]:
    q: Select[Any] = select(EvidenceItemRow).where(
        EvidenceItemRow.investigation_id == investigation_id
    )
    if kind:
        q = q.where(EvidenceItemRow.kind == kind)
    total = s.scalar(select(func.count()).select_from(q.subquery())) or 0
    rows = s.scalars(
        q.order_by(EvidenceItemRow.kind, EvidenceItemRow.evidence_id).limit(limit).offset(offset)
    )
    return [_row(r) for r in rows], int(total)


def evidence_by_ids(s: Session, investigation_id: str, ids: list[str]) -> list[dict[str, Any]]:
    rows = s.scalars(
        select(EvidenceItemRow).where(
            EvidenceItemRow.investigation_id == investigation_id,
            EvidenceItemRow.evidence_id.in_(ids),
        )
    )
    return [_row(r) for r in rows]


def node_stats(s: Session, investigation_id: str | None = None) -> list[dict[str, Any]]:
    """Per-node execution stats from trace events (duration of completed nodes)."""
    q = select(
        TraceEventRow.node,
        func.count(),
        func.avg(TraceEventRow.duration_ms),
        func.percentile_cont(0.95).within_group(TraceEventRow.duration_ms),
    ).where(TraceEventRow.event_type == "node_completed")
    if investigation_id:
        q = q.where(TraceEventRow.investigation_id == investigation_id)
    rows = s.execute(q.group_by(TraceEventRow.node).order_by(TraceEventRow.node)).all()
    return [
        {"node": n, "runs": c, "avg_ms": float(a or 0), "p95_ms": float(p or 0)}
        for n, c, a, p in rows
    ]


def model_usage(s: Session, investigation_id: str | None = None) -> list[dict[str, Any]]:
    q = select(
        TraceEventRow.provider,
        TraceEventRow.model,
        func.count(),
        func.sum(func.coalesce(TraceEventRow.input_tokens, 0)),
        func.sum(func.coalesce(TraceEventRow.output_tokens, 0)),
        func.sum(TraceEventRow.cost_usd),
        func.count().filter(TraceEventRow.status != "ok"),
        func.avg(TraceEventRow.duration_ms),
    ).where(TraceEventRow.event_type == "model_call")
    if investigation_id:
        q = q.where(TraceEventRow.investigation_id == investigation_id)
    rows = s.execute(q.group_by(TraceEventRow.provider, TraceEventRow.model)).all()
    return [
        {
            "provider": p,
            "model": m,
            "calls": c,
            "input_tokens": int(i or 0),
            "output_tokens": int(o or 0),
            "cost_usd": cost,
            "failed_calls": f,
            "avg_latency_ms": float(lat or 0),
        }
        for p, m, c, i, o, cost, f, lat in rows
    ]


def overview(s: Session) -> dict[str, Any]:
    statuses = dict(
        s.execute(
            select(InvestigationRow.status, func.count()).group_by(InvestigationRow.status)
        ).all()
    )
    durations = s.execute(
        select(
            func.avg(
                func.extract("epoch", InvestigationRow.completed_at - InvestigationRow.started_at)
            ),
            func.percentile_cont(0.95).within_group(
                func.extract("epoch", InvestigationRow.completed_at - InvestigationRow.started_at)
            ),
            func.sum(InvestigationRow.total_cost_usd),
            func.sum(InvestigationRow.total_tokens),
        ).where(
            InvestigationRow.completed_at.is_not(None), InvestigationRow.started_at.is_not(None)
        )
    ).one()
    recent = s.scalars(
        select(InvestigationRow).order_by(InvestigationRow.created_at.desc()).limit(8)
    )
    return {
        "incidents": s.scalar(select(func.count()).select_from(IncidentRow)) or 0,
        "investigations": sum(statuses.values()),
        "status_counts": statuses,
        "avg_duration_s": float(durations[0]) if durations[0] is not None else None,
        "p95_duration_s": float(durations[1]) if durations[1] is not None else None,
        "total_cost_usd": durations[2],
        "total_tokens": int(durations[3] or 0),
        "recent": [investigation_summary(r) for r in recent],
        "node_stats": node_stats(s),
        "model_usage": model_usage(s),
    }


def evaluation_runs(s: Session, kind: str | None) -> list[dict[str, Any]]:
    q = select(EvaluationRunRow).order_by(EvaluationRunRow.started_at.desc())
    if kind:
        q = q.where(EvaluationRunRow.kind == kind)
    return [_row(r) for r in s.scalars(q.limit(100))]


def evaluation_run(s: Session, run_id: str) -> dict[str, Any] | None:
    row = s.get(EvaluationRunRow, run_id)
    return _row(row) if row else None


def model_registry(s: Session) -> list[dict[str, Any]]:
    return [
        _row(r)
        for r in s.scalars(select(ModelRegistryRow).order_by(ModelRegistryRow.created_at.desc()))
    ]
