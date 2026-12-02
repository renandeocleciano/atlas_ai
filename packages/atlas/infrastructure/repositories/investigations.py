"""Investigations and the PostgreSQL-backed job queue.

Queue semantics (see ADR-0006):

* ``claim`` uses ``SELECT … FOR UPDATE SKIP LOCKED`` so concurrent workers never take the same job.
* A claimed job holds a **lease** that the worker extends with heartbeats. If a worker dies, the
  lease expires and the job becomes claimable again; the next worker resumes from the LangGraph
  checkpoint rather than starting over.
* All queue timestamps use the **database clock** (``now()``), never the worker's clock, so clock
  skew between hosts cannot make a job invisible or steal a live lease.
* Delivery is **at-least-once**. Workflow nodes are therefore written to be safe to re-run:
  they read data, and their only writes (trace events, evidence, approval requests) are either
  append-only history or idempotent upserts.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, or_, select, update

from atlas.domain.investigation import (
    TERMINAL_STATUSES,
    InvestigationStatus,
    WorkflowVariant,
    transition,
)
from atlas.infrastructure.db import session_scope
from atlas.infrastructure.orm import InvestigationJobRow, InvestigationRow
from atlas.shared.clock import utc_now
from atlas.shared.ids import new_id


@dataclass(frozen=True)
class ClaimedJob:
    job_id: str
    investigation_id: str
    attempt: int
    max_attempts: int


class InvestigationRepository:
    def __init__(self, database_url: str) -> None:
        self._url = database_url

    def create(
        self,
        *,
        incident_id: str,
        variant: WorkflowVariant,
        mode: str,
        requested_by: str,
        max_attempts: int,
        budget: dict[str, Any],
    ) -> InvestigationRow:
        investigation_id = new_id("inv")
        with session_scope(self._url) as s:
            row = InvestigationRow(
                id=investigation_id,
                incident_id=incident_id,
                status=InvestigationStatus.QUEUED.value,
                variant=variant.value,
                mode=mode,
                correlation_id=new_id("corr"),
                requested_by=requested_by,
                budget=budget,
                active_models={},
            )
            s.add(row)
            s.flush()
            s.add(
                InvestigationJobRow(
                    id=new_id("job"),
                    investigation_id=investigation_id,
                    status="queued",
                    max_attempts=max_attempts,
                )
            )
        return row

    def get(self, investigation_id: str) -> InvestigationRow | None:
        with session_scope(self._url) as s:
            return s.get(InvestigationRow, investigation_id)

    def set_status(
        self,
        investigation_id: str,
        target: InvestigationStatus,
        *,
        error: str | None = None,
    ) -> None:
        with session_scope(self._url) as s:
            row = s.get(InvestigationRow, investigation_id, with_for_update=True)
            if row is None:
                raise KeyError(investigation_id)
            current = InvestigationStatus(row.status)
            if current == target:
                return
            row.status = transition(current, target).value
            if target is InvestigationStatus.RUNNING and row.started_at is None:
                row.started_at = utc_now()
            if target in TERMINAL_STATUSES:
                row.completed_at = utc_now()
            if error is not None:
                row.error = error[:4000]

    def save_result(
        self,
        investigation_id: str,
        *,
        report: dict[str, Any] | None,
        active_models: dict[str, Any],
        total_tokens: int,
        total_cost_usd: Decimal | None,
    ) -> None:
        with session_scope(self._url) as s:
            row = s.get(InvestigationRow, investigation_id)
            if row is None:
                raise KeyError(investigation_id)
            row.report = report
            row.active_models = active_models
            row.total_tokens = total_tokens
            row.total_cost_usd = total_cost_usd

    def request_cancel(self, investigation_id: str) -> bool:
        with session_scope(self._url) as s:
            row = s.get(InvestigationRow, investigation_id, with_for_update=True)
            if row is None:
                raise KeyError(investigation_id)
            if InvestigationStatus(row.status) in TERMINAL_STATUSES:
                return False
            row.cancel_requested = True
            if row.status == InvestigationStatus.QUEUED.value:
                row.status = InvestigationStatus.CANCELLED.value
                row.completed_at = utc_now()
                s.execute(
                    update(InvestigationJobRow)
                    .where(InvestigationJobRow.investigation_id == investigation_id)
                    .values(status="done", last_error="cancelled before start")
                )
            return True

    def is_cancel_requested(self, investigation_id: str) -> bool:
        with session_scope(self._url) as s:
            return bool(
                s.scalar(
                    select(InvestigationRow.cancel_requested).where(
                        InvestigationRow.id == investigation_id
                    )
                )
            )


class JobQueue:
    def __init__(self, database_url: str, *, lease_seconds: int = 60) -> None:
        self._url = database_url
        self._lease = timedelta(seconds=lease_seconds)

    def claim(self, worker_id: str) -> ClaimedJob | None:
        now = func.now()
        with session_scope(self._url) as s:
            job = s.scalars(
                select(InvestigationJobRow)
                .where(
                    or_(
                        (InvestigationJobRow.status == "queued")
                        & (InvestigationJobRow.available_at <= now),
                        # Lease expired: the previous worker crashed or hung.
                        (InvestigationJobRow.status == "running")
                        & (InvestigationJobRow.lease_expires_at < now),
                    )
                )
                .order_by(InvestigationJobRow.available_at)
                .limit(1)
                .with_for_update(skip_locked=True)
            ).first()
            if job is None:
                return None
            if job.attempts >= job.max_attempts:
                job.status = "failed"
                job.last_error = (job.last_error or "") + " | attempts exhausted"
                inv = s.get(InvestigationRow, job.investigation_id)
                if inv is not None and inv.status not in {st.value for st in TERMINAL_STATUSES}:
                    inv.status = InvestigationStatus.FAILED.value
                    inv.error = job.last_error
                    inv.completed_at = utc_now()
                return None
            job.status = "running"
            job.attempts += 1
            job.lease_owner = worker_id
            job.lease_expires_at = now + self._lease
            s.flush()
            return ClaimedJob(job.id, job.investigation_id, job.attempts, job.max_attempts)

    def heartbeat(self, job_id: str, worker_id: str) -> bool:
        """Extend the lease. Returns False if this worker no longer owns the job."""
        with session_scope(self._url) as s:
            result = s.execute(
                update(InvestigationJobRow)
                .where(
                    InvestigationJobRow.id == job_id,
                    InvestigationJobRow.lease_owner == worker_id,
                    InvestigationJobRow.status == "running",
                )
                .values(lease_expires_at=func.now() + self._lease)
            )
            return bool(result.rowcount)  # type: ignore[attr-defined]

    def complete(self, job_id: str) -> None:
        with session_scope(self._url) as s:
            s.execute(
                update(InvestigationJobRow)
                .where(InvestigationJobRow.id == job_id)
                .values(status="done", lease_owner=None, lease_expires_at=None)
            )

    def retry_later(self, job_id: str, error: str, delay_seconds: float) -> None:
        with session_scope(self._url) as s:
            s.execute(
                update(InvestigationJobRow)
                .where(InvestigationJobRow.id == job_id)
                .values(
                    status="queued",
                    lease_owner=None,
                    lease_expires_at=None,
                    last_error=error[:4000],
                    available_at=func.now() + timedelta(seconds=delay_seconds),
                )
            )

    def fail(self, job_id: str, error: str) -> None:
        with session_scope(self._url) as s:
            s.execute(
                update(InvestigationJobRow)
                .where(InvestigationJobRow.id == job_id)
                .values(
                    status="failed",
                    lease_owner=None,
                    lease_expires_at=None,
                    last_error=error[:4000],
                )
            )
