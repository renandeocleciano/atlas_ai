"""Run one claimed investigation job: build the graph, resume or start, persist the outcome.

Failure handling, by type:

* ``InvestigationCancelledError`` – terminal ``cancelled``; no retry.
* Retryable model / database errors – job goes back to the queue with backoff; the next attempt
  resumes from the last checkpoint, so completed nodes (and sibling branches that finished in the
  failed super-step) are not re-executed.
* Anything else – retried up to ``max_attempts``, then terminal ``failed`` with the error recorded.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from decimal import Decimal
from typing import Any

from langgraph.checkpoint.postgres import PostgresSaver
from sqlalchemy.exc import OperationalError

from atlas.agents.graph import build_graph, initial_state
from atlas.agents.runtime import InvestigationCancelledError
from atlas.application.approvals import proposals_from_report
from atlas.application.tracing import TraceEvent, TraceEventType
from atlas.bootstrap import Container
from atlas.domain.investigation import InvestigationStatus, WorkflowVariant
from atlas.infrastructure.repositories.approvals import ApprovalRepository
from atlas.infrastructure.repositories.investigations import ClaimedJob
from atlas.model_gateway.types import ModelError
from atlas.shared.observability import bind_context, get_logger, get_tracer

log = get_logger(__name__)
tracer = get_tracer(__name__)


@contextmanager
def checkpointer(url: str) -> Iterator[PostgresSaver]:
    with PostgresSaver.from_conn_string(url) as saver:
        yield saver


class Heartbeat:
    """Extends the job lease in the background while the workflow runs."""

    def __init__(self, container: Container, job_id: str, worker_id: str) -> None:
        self._stop = threading.Event()
        self._lost = threading.Event()
        self._thread = threading.Thread(
            target=self._run, args=(container, job_id, worker_id), daemon=True
        )

    def _run(self, container: Container, job_id: str, worker_id: str) -> None:
        interval = max(1.0, container.settings.worker_lease_seconds / 3)
        while not self._stop.wait(interval):
            if not container.queue.heartbeat(job_id, worker_id):
                log.error("lease_lost", job_id=job_id)
                self._lost.set()
                return

    def __enter__(self) -> Heartbeat:
        self._thread.start()
        return self

    def __exit__(self, *_: Any) -> None:
        self._stop.set()
        self._thread.join(timeout=5)

    @property
    def lost(self) -> bool:
        return self._lost.is_set()


def run_job(container: Container, job: ClaimedJob, worker_id: str) -> InvestigationStatus:
    row = container.investigations.get(job.investigation_id)
    if row is None:
        container.queue.fail(job.job_id, "investigation row missing")
        return InvestigationStatus.FAILED
    with (
        bind_context(correlation_id=row.correlation_id, investigation_id=row.id),
        tracer.start_as_current_span(
            "investigation.run",
            attributes={"atlas.investigation_id": row.id, "atlas.attempt": job.attempt},
        ),
    ):
        return _run(container, job, worker_id, row)


def _run(container: Container, job: ClaimedJob, worker_id: str, row: Any) -> InvestigationStatus:
    investigations = container.investigations
    if row.status == InvestigationStatus.QUEUED.value:
        investigations.set_status(row.id, InvestigationStatus.RUNNING)
    container.recorder.record(
        TraceEvent(
            investigation_id=row.id,
            event_type=TraceEventType.STATE_TRANSITION,
            attempt=job.attempt,
            payload={"to": "running", "worker": worker_id, "attempt": job.attempt},
        )
    )
    deps = container.workflow_deps(row.id, attempt=job.attempt, budget=row.budget)
    variant = WorkflowVariant(row.variant)
    config: dict[str, Any] = {"configurable": {"thread_id": row.id}, "recursion_limit": 50}

    try:
        with (
            checkpointer(container.checkpoint_url) as saver,
            Heartbeat(container, job.job_id, worker_id) as heartbeat,
        ):
            graph = build_graph(deps, variant, saver)
            snapshot = graph.get_state(config)
            resuming = bool(snapshot.next)
            if resuming:
                log.info("investigation_resuming", next=list(snapshot.next), attempt=job.attempt)
                container.recorder.record(
                    TraceEvent(
                        investigation_id=row.id,
                        event_type=TraceEventType.RETRY,
                        attempt=job.attempt,
                        payload={
                            "resumed_from_checkpoint": True,
                            "pending_nodes": list(snapshot.next),
                        },
                    )
                )
                final = graph.invoke(None, config, durability="sync")
            elif snapshot.values.get("report"):
                final = snapshot.values  # Completed earlier; only the persistence step failed.
            else:
                final = graph.invoke(
                    initial_state(row.id, row.incident_id, variant), config, durability="sync"
                )
            if heartbeat.lost:
                raise RuntimeError("lease lost during execution; another worker may own the job")
    except InvestigationCancelledError:
        investigations.set_status(row.id, InvestigationStatus.CANCELLED, error="cancelled by user")
        container.queue.complete(job.job_id)
        return InvestigationStatus.CANCELLED
    except (ModelError, OperationalError) as exc:
        retryable = getattr(exc, "retryable", True)
        return _failed(container, job, row.id, exc, retryable=retryable)
    except Exception as exc:
        return _failed(container, job, row.id, exc, retryable=True)

    report = final.get("report")
    budget = deps.budget.snapshot()
    status = (
        InvestigationStatus.BUDGET_EXHAUSTED
        if report and report.get("is_partial")
        else InvestigationStatus.COMPLETED
    )
    investigations.save_result(
        row.id,
        report=report,
        active_models={
            "provenance": final.get("provenance", []),
            "classification_backend": (final.get("classification") or {}).get("backend"),
            "routing_mode": container.settings.mode.value,
        },
        total_tokens=int(str(budget["tokens"])),
        total_cost_usd=None if budget["unpriced_calls"] else Decimal(str(budget["cost_usd"])),
    )
    if report:
        ApprovalRepository(container.settings.database_url).create_many(
            proposals_from_report(row.id, report)
        )
    investigations.set_status(row.id, status)
    container.queue.complete(job.job_id)
    container.recorder.record(
        TraceEvent(
            investigation_id=row.id,
            event_type=TraceEventType.STATE_TRANSITION,
            attempt=job.attempt,
            payload={"to": status.value, "budget": budget},
        )
    )
    return status


def _failed(
    container: Container, job: ClaimedJob, investigation_id: str, exc: Exception, *, retryable: bool
) -> InvestigationStatus:
    message = f"{type(exc).__name__}: {exc}"[:2000]
    log.error("investigation_attempt_failed", error=message, attempt=job.attempt)
    container.recorder.record(
        TraceEvent(
            investigation_id=investigation_id,
            event_type=TraceEventType.STATE_TRANSITION,
            attempt=job.attempt,
            status="error",
            payload={"error": message, "will_retry": retryable and job.attempt < job.max_attempts},
        )
    )
    if retryable and job.attempt < job.max_attempts:
        container.investigations.set_status(investigation_id, InvestigationStatus.QUEUED)
        container.queue.retry_later(job.job_id, message, delay_seconds=2.0 * 2**job.attempt)
        return InvestigationStatus.QUEUED
    container.investigations.set_status(investigation_id, InvestigationStatus.FAILED, error=message)
    container.queue.fail(job.job_id, message)
    return InvestigationStatus.FAILED
