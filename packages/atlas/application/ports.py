"""Ports: the interfaces the application needs from the outside world.

Only boundaries with more than one real implementation, or that tests must replace, get a port.
Each is a ``Protocol`` so adapters need not inherit from anything.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Protocol

from pydantic import BaseModel, Field

from atlas.application.tracing import TraceEvent
from atlas.domain.classification import ClassificationOutcome
from atlas.domain.evidence import Evidence
from atlas.domain.incidents import Incident
from atlas.domain.records import (
    DomainEvent,
    LedgerEntry,
    LogEntry,
    MetricSample,
    PaymentAttempt,
    StateSnapshot,
    TraceSpan,
)


class IncidentDataReader(Protocol):
    """Read-only access to operational records, always scoped to a single incident."""

    def get_incident(self, incident_id: str) -> Incident | None: ...

    def data_inventory(self, incident_id: str) -> dict[str, int]: ...

    def list_logs(
        self,
        incident_id: str,
        *,
        service: str | None = None,
        level: str | None = None,
        event: str | None = None,
        correlation_id: str | None = None,
        limit: int = 200,
    ) -> list[LogEntry]: ...

    def list_spans(
        self,
        incident_id: str,
        *,
        trace_id: str | None = None,
        operation: str | None = None,
        limit: int = 200,
    ) -> list[TraceSpan]: ...

    def list_metrics(
        self, incident_id: str, *, metric: str | None = None, limit: int = 500
    ) -> list[MetricSample]: ...

    def list_payment_attempts(
        self, incident_id: str, *, order_id: str | None = None
    ) -> list[PaymentAttempt]: ...

    def list_ledger_entries(
        self, incident_id: str, *, order_id: str | None = None
    ) -> list[LedgerEntry]: ...

    def list_events(
        self,
        incident_id: str,
        *,
        aggregate_type: str | None = None,
        aggregate_id: str | None = None,
    ) -> list[DomainEvent]: ...

    def list_state_snapshots(self, incident_id: str) -> list[StateSnapshot]: ...


class RetrievalQuery(BaseModel):
    text: str = Field(min_length=2, max_length=500)
    k: int = Field(default=5, ge=1, le=20)
    doc_types: list[str] | None = None
    service: str | None = None


class RetrievedChunk(BaseModel):
    chunk_id: str
    document_id: str
    document_key: str
    title: str
    source_path: str
    doc_type: str
    service: str | None
    version: int
    section: str | None
    chunk_index: int
    content: str
    score: float
    lexical_rank: int | None
    vector_rank: int | None
    matched_terms: list[str] = Field(default_factory=list)
    flagged_instructions: list[str] = Field(default_factory=list)
    # Front-matter lifecycle status, e.g. "superseded". None means current.
    status: str | None = None

    @property
    def evidence_id(self) -> str:
        return f"doc:{self.chunk_id}"


class DocumentSearch(Protocol):
    def search(self, query: RetrievalQuery) -> list[RetrievedChunk]: ...


class TraceRecorder(Protocol):
    """Persists the observable history of an investigation: trace events and evidence."""

    def record(self, event: TraceEvent) -> None: ...

    def record_evidence(self, investigation_id: str, evidence: Sequence[Evidence]) -> None: ...


class IncidentClassifier(Protocol):
    @property
    def backend(self) -> str: ...

    def classify(
        self,
        incident: Incident,
        context: str | None = None,
        *,
        budget: Any = None,
        observer: Any = None,
    ) -> ClassificationOutcome:
        """``budget`` and ``observer`` are the investigation's model budget and call observer, so
        model-backed classifiers are traced and budgeted like any other call. Backends that make
        no model calls ignore them."""
        ...


class CancellationProbe(Protocol):
    def is_cancel_requested(self, investigation_id: str) -> bool: ...


class NullRecorder:
    """Recorder that keeps events in memory. Used by evaluation runs and unit tests."""

    def __init__(self) -> None:
        self.events: list[TraceEvent] = []
        self.evidence: dict[str, Evidence] = {}

    def record(self, event: TraceEvent) -> None:
        self.events.append(event)

    def record_evidence(self, investigation_id: str, evidence: Sequence[Evidence]) -> None:
        for item in evidence:
            self.evidence[item.id] = item


def as_payload(model: BaseModel) -> dict[str, Any]:
    return model.model_dump(mode="json")
