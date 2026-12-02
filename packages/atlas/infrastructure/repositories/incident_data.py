"""Read-only, incident-scoped access to operational records (implements ``IncidentDataReader``).

Every query filters by ``incident_id`` and runs under a statement timeout. There is no method that
accepts free-form SQL or reads across incidents.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from atlas.domain.incidents import Incident, Severity
from atlas.domain.records import (
    DomainEvent,
    LedgerDirection,
    LedgerEntry,
    LogEntry,
    MetricSample,
    PaymentAttempt,
    PaymentStatus,
    StateSnapshot,
    TraceSpan,
)
from atlas.infrastructure.db import session_scope
from atlas.infrastructure.orm import (
    DomainEventRow,
    IncidentRow,
    LedgerEntryRow,
    LogEntryRow,
    MetricSampleRow,
    PaymentTransactionRow,
    StateSnapshotRow,
    TraceSpanRow,
)

TOOL_STATEMENT_TIMEOUT_MS = 5_000


def incident_from_row(row: IncidentRow) -> Incident:
    return Incident(
        id=row.id,
        slug=row.slug,
        title=row.title,
        description=row.description,
        service=row.service,
        reported_at=row.reported_at,
        reported_severity=Severity(row.reported_severity),
        tenant_id=row.tenant_id,
        tags=list(row.tags or []),
    )


class SqlIncidentDataReader:
    def __init__(self, database_url: str) -> None:
        self._url = database_url

    def _session(self) -> Any:
        return session_scope(self._url, statement_timeout_ms=TOOL_STATEMENT_TIMEOUT_MS)

    def get_incident(self, incident_id: str) -> Incident | None:
        with self._session() as s:
            row = s.get(IncidentRow, incident_id)
            return incident_from_row(row) if row else None

    def data_inventory(self, incident_id: str) -> dict[str, int]:
        tables: dict[str, Any] = {
            "logs": LogEntryRow,
            "spans": TraceSpanRow,
            "metrics": MetricSampleRow,
            "payment_attempts": PaymentTransactionRow,
            "ledger_entries": LedgerEntryRow,
            "domain_events": DomainEventRow,
            "state_snapshots": StateSnapshotRow,
        }
        with self._session() as s:
            return {
                name: int(
                    s.scalar(
                        select(func.count())
                        .select_from(model)
                        .where(model.incident_id == incident_id)
                    )
                    or 0
                )
                for name, model in tables.items()
            }

    def list_logs(
        self,
        incident_id: str,
        *,
        service: str | None = None,
        level: str | None = None,
        event: str | None = None,
        correlation_id: str | None = None,
        limit: int = 200,
    ) -> list[LogEntry]:
        q = select(LogEntryRow).where(LogEntryRow.incident_id == incident_id)
        if service:
            q = q.where(LogEntryRow.service == service)
        if level:
            q = q.where(LogEntryRow.level == level)
        if event:
            q = q.where(LogEntryRow.event == event)
        if correlation_id:
            q = q.where(LogEntryRow.correlation_id == correlation_id)
        q = q.order_by(LogEntryRow.ts, LogEntryRow.id).limit(limit)
        with self._session() as s:
            return [
                LogEntry(
                    id=r.id,
                    ts=r.ts,
                    service=r.service,
                    level=r.level,
                    event=r.event,
                    message=r.message,
                    correlation_id=r.correlation_id,
                    trace_id=r.trace_id,
                    attributes=r.attributes or {},
                )
                for r in s.scalars(q)
            ]

    def list_spans(
        self,
        incident_id: str,
        *,
        trace_id: str | None = None,
        operation: str | None = None,
        limit: int = 200,
    ) -> list[TraceSpan]:
        q = select(TraceSpanRow).where(TraceSpanRow.incident_id == incident_id)
        if trace_id:
            q = q.where(TraceSpanRow.trace_id == trace_id)
        if operation:
            q = q.where(TraceSpanRow.operation == operation)
        q = q.order_by(TraceSpanRow.start_ts, TraceSpanRow.id).limit(limit)
        with self._session() as s:
            return [
                TraceSpan(
                    id=r.id,
                    trace_id=r.trace_id,
                    span_id=r.span_id,
                    parent_span_id=r.parent_span_id,
                    service=r.service,
                    operation=r.operation,
                    start_ts=r.start_ts,
                    duration_ms=r.duration_ms,
                    status=r.status,
                    attributes=r.attributes or {},
                )
                for r in s.scalars(q)
            ]

    def list_metrics(
        self, incident_id: str, *, metric: str | None = None, limit: int = 500
    ) -> list[MetricSample]:
        q = select(MetricSampleRow).where(MetricSampleRow.incident_id == incident_id)
        if metric:
            q = q.where(MetricSampleRow.metric == metric)
        q = q.order_by(MetricSampleRow.ts, MetricSampleRow.id).limit(limit)
        with self._session() as s:
            return [
                MetricSample(
                    id=r.id, metric=r.metric, ts=r.ts, value=r.value, labels=r.labels or {}
                )
                for r in s.scalars(q)
            ]

    def list_payment_attempts(
        self, incident_id: str, *, order_id: str | None = None
    ) -> list[PaymentAttempt]:
        q = select(PaymentTransactionRow).where(PaymentTransactionRow.incident_id == incident_id)
        if order_id:
            q = q.where(PaymentTransactionRow.order_id == order_id)
        q = q.order_by(PaymentTransactionRow.created_at, PaymentTransactionRow.id)
        with self._session() as s:
            return [
                PaymentAttempt(
                    id=r.id,
                    payment_id=r.payment_id,
                    order_id=r.order_id,
                    idempotency_key=r.idempotency_key,
                    provider_ref=r.provider_ref,
                    amount=r.amount,
                    currency=r.currency,
                    status=PaymentStatus(r.status),
                    created_at=r.created_at,
                    attempt_number=r.attempt_number,
                    attributes=r.attributes or {},
                )
                for r in s.scalars(q)
            ]

    def list_ledger_entries(
        self, incident_id: str, *, order_id: str | None = None
    ) -> list[LedgerEntry]:
        q = select(LedgerEntryRow).where(LedgerEntryRow.incident_id == incident_id)
        if order_id:
            q = q.where(LedgerEntryRow.order_id == order_id)
        q = q.order_by(LedgerEntryRow.posted_at, LedgerEntryRow.id)
        with self._session() as s:
            return [
                LedgerEntry(
                    id=r.id,
                    journal_id=r.journal_id,
                    payment_id=r.payment_id,
                    order_id=r.order_id,
                    account=r.account,
                    direction=LedgerDirection(r.direction),
                    amount=r.amount,
                    currency=r.currency,
                    posted_at=r.posted_at,
                )
                for r in s.scalars(q)
            ]

    def list_events(
        self,
        incident_id: str,
        *,
        aggregate_type: str | None = None,
        aggregate_id: str | None = None,
    ) -> list[DomainEvent]:
        q = select(DomainEventRow).where(DomainEventRow.incident_id == incident_id)
        if aggregate_type:
            q = q.where(DomainEventRow.aggregate_type == aggregate_type)
        if aggregate_id:
            q = q.where(DomainEventRow.aggregate_id == aggregate_id)
        q = q.order_by(DomainEventRow.aggregate_id, DomainEventRow.aggregate_version)
        with self._session() as s:
            return [
                DomainEvent(
                    id=r.id,
                    event_id=r.event_id,
                    aggregate_type=r.aggregate_type,
                    aggregate_id=r.aggregate_id,
                    aggregate_version=r.aggregate_version,
                    event_type=r.event_type,
                    event_ts=r.event_ts,
                    processed_ts=r.processed_ts,
                    payload=r.payload or {},
                )
                for r in s.scalars(q)
            ]

    def list_state_snapshots(self, incident_id: str) -> list[StateSnapshot]:
        q = (
            select(StateSnapshotRow)
            .where(StateSnapshotRow.incident_id == incident_id)
            .order_by(StateSnapshotRow.observed_at)
        )
        with self._session() as s:
            return [
                StateSnapshot(
                    id=r.id,
                    aggregate_type=r.aggregate_type,
                    aggregate_id=r.aggregate_id,
                    observed_state=r.observed_state or {},
                    observed_at=r.observed_at,
                    source=r.source,
                )
                for r in s.scalars(q)
            ]


def list_incidents(session: Session) -> list[IncidentRow]:
    return list(session.scalars(select(IncidentRow).order_by(IncidentRow.reported_at.desc())))
