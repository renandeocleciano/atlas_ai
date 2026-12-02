"""PostgreSQL trace recorder. Each event is its own short transaction so progress is visible
to the UI while the workflow is still running, and a crash loses at most the event in flight."""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

from atlas.application.tracing import TraceEvent, TraceEventType
from atlas.domain.evidence import Evidence
from atlas.infrastructure.db import session_scope
from atlas.infrastructure.orm import EvidenceItemRow, TraceEventRow
from atlas.shared.observability import redact


class SqlTraceRecorder:
    def __init__(self, database_url: str) -> None:
        self._url = database_url

    def record(self, event: TraceEvent) -> None:
        with session_scope(self._url) as s:
            s.add(
                TraceEventRow(
                    investigation_id=event.investigation_id,
                    event_type=event.event_type.value,
                    node=event.node,
                    agent=event.agent,
                    task_id=event.task_id,
                    attempt=event.attempt,
                    ts=event.ts,
                    duration_ms=event.duration_ms,
                    status=event.status,
                    provider=event.provider,
                    model=event.model,
                    input_tokens=event.input_tokens,
                    output_tokens=event.output_tokens,
                    cost_usd=event.cost_usd,
                    payload=redact(event.payload),
                )
            )

    def record_evidence(self, investigation_id: str, evidence: Sequence[Evidence]) -> None:
        if not evidence:
            return
        rows = {
            e.id: {
                "investigation_id": investigation_id,
                "evidence_id": e.id,
                "kind": e.kind.value,
                "source": e.source,
                "summary": redact(e.summary),
                "excerpt": redact(e.excerpt) if e.excerpt else None,
                "collected_by": e.collected_by,
                "metadata": redact(e.metadata),
            }
            for e in evidence
        }
        stmt = insert(EvidenceItemRow).values(list(rows.values()))
        # Idempotent: a resumed workflow re-collecting the same evidence is a no-op.
        stmt = stmt.on_conflict_do_nothing(index_elements=["investigation_id", "evidence_id"])
        with session_scope(self._url) as s:
            s.execute(stmt)

    def usage_totals(self, investigation_id: str) -> tuple[int, int, Decimal]:
        """(model calls, tokens, cost) already spent: used to restore the budget on resume."""
        with session_scope(self._url) as s:
            row = s.execute(
                select(
                    func.count(),
                    func.coalesce(
                        func.sum(
                            func.coalesce(TraceEventRow.input_tokens, 0)
                            + func.coalesce(TraceEventRow.output_tokens, 0)
                        ),
                        0,
                    ),
                    func.coalesce(func.sum(TraceEventRow.cost_usd), 0),
                ).where(
                    TraceEventRow.investigation_id == investigation_id,
                    TraceEventRow.event_type == TraceEventType.MODEL_CALL.value,
                )
            ).one()
            return int(row[0]), int(row[1]), Decimal(row[2] if row[2] is not None else 0)

    def unpriced_calls(self, investigation_id: str) -> int:
        """Successful model calls whose cost is unknown (no price for the model). When non-zero,
        the investigation's total cost must be reported as unknown, not as the partial sum."""
        with session_scope(self._url) as s:
            return int(
                s.scalar(
                    select(func.count()).where(
                        TraceEventRow.investigation_id == investigation_id,
                        TraceEventRow.event_type == TraceEventType.MODEL_CALL.value,
                        TraceEventRow.status == "ok",
                        TraceEventRow.cost_usd.is_(None),
                    )
                )
                or 0
            )
