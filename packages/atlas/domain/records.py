"""Operational records an investigation can inspect.

These are plain immutable value objects. They intentionally mirror what a real system would emit
(structured logs, spans, payment attempts, ledger postings, domain events, metrics) so that the
deterministic analysers in ``atlas.domain.analysis`` operate on realistic shapes.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class _Record(BaseModel):
    model_config = ConfigDict(frozen=True)


class LogEntry(_Record):
    id: str
    ts: datetime
    service: str
    level: str
    event: str
    message: str
    correlation_id: str | None = None
    trace_id: str | None = None
    attributes: dict[str, Any] = Field(default_factory=dict)

    @property
    def evidence_id(self) -> str:
        return f"log:{self.id}"


class TraceSpan(_Record):
    id: str
    trace_id: str
    span_id: str
    parent_span_id: str | None = None
    service: str
    operation: str
    start_ts: datetime
    duration_ms: float
    status: str  # ok | error | timeout
    attributes: dict[str, Any] = Field(default_factory=dict)

    @property
    def evidence_id(self) -> str:
        return f"span:{self.id}"


class PaymentStatus(StrEnum):
    CREATED = "created"
    PENDING = "pending"
    AUTHORIZED = "authorized"
    CAPTURED = "captured"
    FAILED = "failed"
    UNKNOWN = "unknown"  # Outcome not known to the caller, e.g. after a timeout.
    REFUNDED = "refunded"


class PaymentAttempt(_Record):
    """One attempt to charge, as recorded by the payment service (not the provider)."""

    id: str
    payment_id: str
    order_id: str
    idempotency_key: str | None
    provider_ref: str | None
    amount: Decimal
    currency: str
    status: PaymentStatus
    created_at: datetime
    attempt_number: int = 1
    attributes: dict[str, Any] = Field(default_factory=dict)

    @property
    def evidence_id(self) -> str:
        return f"payment:{self.id}"


class LedgerDirection(StrEnum):
    DEBIT = "debit"
    CREDIT = "credit"


class LedgerEntry(_Record):
    id: str
    journal_id: str
    payment_id: str | None
    order_id: str | None
    account: str
    direction: LedgerDirection
    amount: Decimal
    currency: str
    posted_at: datetime

    @property
    def evidence_id(self) -> str:
        return f"ledger:{self.id}"


class DomainEvent(_Record):
    id: str
    event_id: str
    aggregate_type: str
    aggregate_id: str
    aggregate_version: int
    event_type: str
    event_ts: datetime  # When the producer says it happened (not authoritative for ordering).
    processed_ts: datetime | None  # When the consumer applied it.
    payload: dict[str, Any] = Field(default_factory=dict)

    @property
    def evidence_id(self) -> str:
        return f"event:{self.id}"


class MetricSample(_Record):
    id: str
    metric: str
    ts: datetime
    value: float
    labels: dict[str, str] = Field(default_factory=dict)

    @property
    def evidence_id(self) -> str:
        return f"metric:{self.id}"


class StateSnapshot(_Record):
    """A consumer read-model snapshot, used to check derived state against the event stream."""

    id: str
    aggregate_type: str
    aggregate_id: str
    observed_state: dict[str, Any]
    observed_at: datetime
    source: str

    @property
    def evidence_id(self) -> str:
        return f"snapshot:{self.id}"
