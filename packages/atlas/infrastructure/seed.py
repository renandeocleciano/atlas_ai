"""Load synthetic incident bundles from ``datasets/incidents`` into PostgreSQL. Idempotent."""

from __future__ import annotations

import json
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy import delete
from sqlalchemy.orm import Session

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

_RECORD_TABLES = (
    LogEntryRow,
    TraceSpanRow,
    PaymentTransactionRow,
    LedgerEntryRow,
    DomainEventRow,
    MetricSampleRow,
    StateSnapshotRow,
)


def _dt(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def load_bundle(session: Session, directory: Path, dataset_version: str) -> str:
    def read(name: str) -> Any:
        return json.loads((directory / name).read_text())

    incident = read("incident.json")
    incident_id = str(incident["id"])
    row = session.get(IncidentRow, incident_id)
    if row is None:
        row = IncidentRow(id=incident_id)
        session.add(row)
    row.slug = incident["slug"]
    row.title = incident["title"]
    row.description = incident["description"]
    row.service = incident["service"]
    row.reported_at = _dt(incident["reported_at"])  # type: ignore[assignment]
    row.reported_severity = incident["reported_severity"]
    row.tags = incident.get("tags", [])
    row.dataset_version = dataset_version
    session.flush()
    # Records are replaced wholesale; investigations (which reference the incident) are kept.
    for table in _RECORD_TABLES:
        session.execute(delete(table).where(table.incident_id == incident_id))

    session.add_all(
        LogEntryRow(
            incident_id=incident_id,
            id=x["id"],
            ts=_dt(x["ts"]),
            service=x["service"],
            level=x["level"],
            event=x["event"],
            message=x["message"],
            correlation_id=x["correlation_id"],
            trace_id=x["trace_id"],
            attributes=x["attributes"],
        )
        for x in read("logs.json")
    )
    session.add_all(
        TraceSpanRow(
            incident_id=incident_id,
            id=x["id"],
            trace_id=x["trace_id"],
            span_id=x["span_id"],
            parent_span_id=x["parent_span_id"],
            service=x["service"],
            operation=x["operation"],
            start_ts=_dt(x["start_ts"]),
            duration_ms=x["duration_ms"],
            status=x["status"],
            attributes=x["attributes"],
        )
        for x in read("spans.json")
    )
    session.add_all(
        PaymentTransactionRow(
            incident_id=incident_id,
            id=x["id"],
            payment_id=x["payment_id"],
            order_id=x["order_id"],
            idempotency_key=x["idempotency_key"],
            provider_ref=x["provider_ref"],
            amount=Decimal(x["amount"]),
            currency=x["currency"],
            status=x["status"],
            created_at=_dt(x["created_at"]),
            attempt_number=x["attempt_number"],
            attributes=x["attributes"],
        )
        for x in read("payments.json")
    )
    session.add_all(
        LedgerEntryRow(
            incident_id=incident_id,
            id=x["id"],
            journal_id=x["journal_id"],
            payment_id=x["payment_id"],
            order_id=x["order_id"],
            account=x["account"],
            direction=x["direction"],
            amount=Decimal(x["amount"]),
            currency=x["currency"],
            posted_at=_dt(x["posted_at"]),
        )
        for x in read("ledger.json")
    )
    session.add_all(
        DomainEventRow(
            incident_id=incident_id,
            id=x["id"],
            event_id=x["event_id"],
            aggregate_type=x["aggregate_type"],
            aggregate_id=x["aggregate_id"],
            aggregate_version=x["aggregate_version"],
            event_type=x["event_type"],
            event_ts=_dt(x["event_ts"]),
            processed_ts=_dt(x["processed_ts"]),
            payload=x["payload"],
        )
        for x in read("events.json")
    )
    session.add_all(
        MetricSampleRow(
            incident_id=incident_id,
            id=x["id"],
            metric=x["metric"],
            ts=_dt(x["ts"]),
            value=x["value"],
            labels=x["labels"],
        )
        for x in read("metrics.json")
    )
    session.add_all(
        StateSnapshotRow(
            incident_id=incident_id,
            id=x["id"],
            aggregate_type=x["aggregate_type"],
            aggregate_id=x["aggregate_id"],
            observed_state=x["observed_state"],
            observed_at=_dt(x["observed_at"]),
            source=x["source"],
        )
        for x in read("snapshots.json")
    )
    return incident_id
