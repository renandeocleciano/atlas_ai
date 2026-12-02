"""Durability: job leases, crash recovery from PostgreSQL checkpoints, lost checkpoints."""

from __future__ import annotations

from collections import Counter
from typing import Any

import pytest
from sqlalchemy import text

from atlas.bootstrap import Container
from atlas.domain.investigation import InvestigationStatus, WorkflowVariant
from atlas.infrastructure.db import session_scope
from investigation_worker.runner import run_job
from tests.conftest import INCIDENT_A, INCIDENT_B
from tests.integration.conftest import drain

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("clean_investigations")]


def enqueue(
    container: Container,
    incident: str = INCIDENT_B,
    variant: WorkflowVariant = WorkflowVariant.MULTI_AGENT_RAG,
) -> str:
    row = container.investigations.create(
        incident_id=incident,
        variant=variant,
        mode="demo",
        requested_by="test",
        max_attempts=3,
        budget={},
    )
    return row.id


def node_events(
    db_url: str, investigation_id: str, event_type: str = "node_started"
) -> Counter[str]:
    with session_scope(db_url) as s:
        rows = s.execute(
            text("SELECT node FROM trace_events WHERE investigation_id = :i AND event_type = :t"),
            {"i": investigation_id, "t": event_type},
        ).scalars()
        return Counter(rows)


def test_a_job_is_claimed_by_exactly_one_worker(container: Container) -> None:
    enqueue(container)
    first = container.queue.claim("w1")
    assert first is not None
    assert container.queue.claim("w2") is None
    assert container.queue.heartbeat(first.job_id, "w2") is False
    assert container.queue.heartbeat(first.job_id, "w1") is True


def test_expired_lease_is_reclaimed(container: Container, db_url: str) -> None:
    enqueue(container)
    first = container.queue.claim("w1")
    assert first is not None
    with session_scope(db_url) as s:
        s.execute(text("UPDATE investigation_jobs SET lease_expires_at = now() - interval '1 s'"))
    second = container.queue.claim("w2")
    assert second is not None and second.job_id == first.job_id and second.attempt == 2


def test_attempts_exhausted_marks_investigation_failed(container: Container, db_url: str) -> None:
    investigation_id = enqueue(container)
    with session_scope(db_url) as s:
        s.execute(text("UPDATE investigation_jobs SET attempts = max_attempts"))
    assert container.queue.claim("w1") is None
    row = container.investigations.get(investigation_id)
    assert row is not None and row.status == InvestigationStatus.FAILED.value


def test_worker_crash_resumes_from_postgres_checkpoint(container: Container, db_url: str) -> None:
    investigation_id = enqueue(container, INCIDENT_A)
    real_reader = container.reader
    crashed = {"done": False}

    class CrashOnce:
        def __getattr__(self, name: str) -> Any:
            return getattr(real_reader, name)

        def list_ledger_entries(self, *args: Any, **kwargs: Any) -> Any:
            if not crashed["done"]:
                crashed["done"] = True
                raise ConnectionResetError("simulated worker/network failure")
            return real_reader.list_ledger_entries(*args, **kwargs)

    container.__dict__["reader"] = CrashOnce()  # Override the cached adapter.
    job = container.queue.claim("w1")
    assert job is not None
    assert run_job(container, job, "w1") is InvestigationStatus.QUEUED  # Retry scheduled.

    drain(container, "w2")
    row = container.investigations.get(investigation_id)
    assert row is not None and row.status == InvestigationStatus.COMPLETED.value
    assert row.report is not None and row.report["hypotheses"][0]["code"] == (
        "RETRY_WITHOUT_IDEMPOTENCY_KEY"
    )
    starts = node_events(db_url, investigation_id, "node_started")
    completed = node_events(db_url, investigation_id, "node_completed")
    # Only the node that crashed ran twice; everything that had completed was restored from the
    # checkpoint, including the sibling specialist that finished in the same super-step.
    assert starts["transaction"] == completed["transaction"] + 1
    for node in set(starts) - {"transaction"}:
        assert starts[node] == completed[node], node
    assert starts["intake"] == 1 and starts["telemetry"] == completed["telemetry"]
    with session_scope(db_url) as s:
        resumed = s.execute(
            text(
                "SELECT count(*) FROM trace_events WHERE investigation_id = :i AND event_type = 'retry' "
                "AND payload->>'resumed_from_checkpoint' = 'true'"
            ),
            {"i": investigation_id},
        ).scalar()
        approvals = s.execute(
            text("SELECT count(*) FROM approval_requests WHERE investigation_id = :i"),
            {"i": investigation_id},
        ).scalar()
    assert resumed == 1
    assert approvals == 3


def test_lost_checkpoint_restarts_cleanly(container: Container, db_url: str) -> None:
    """If checkpoints are gone (e.g. table truncated), the job restarts from scratch, and the
    idempotent writes (evidence, approvals) do not duplicate."""
    investigation_id = enqueue(container, INCIDENT_A)
    drain(container)
    with session_scope(db_url) as s:
        s.execute(text("DELETE FROM checkpoints WHERE thread_id = :i"), {"i": investigation_id})
        s.execute(
            text("DELETE FROM checkpoint_writes WHERE thread_id = :i"), {"i": investigation_id}
        )
        s.execute(
            text("UPDATE investigations SET status = 'queued' WHERE id = :i"),
            {"i": investigation_id},
        )
        s.execute(text("UPDATE investigation_jobs SET status = 'queued', attempts = 0"))
        before = s.execute(text("SELECT count(*) FROM evidence_items")).scalar()
    drain(container)
    row = container.investigations.get(investigation_id)
    assert row is not None and row.status == InvestigationStatus.COMPLETED.value
    with session_scope(db_url) as s:
        after = s.execute(text("SELECT count(*) FROM evidence_items")).scalar()
        approvals = s.execute(text("SELECT count(*) FROM approval_requests")).scalar()
    assert after == before
    assert approvals == 3


def test_cancel_running_investigation(container: Container) -> None:
    investigation_id = enqueue(container)
    job = container.queue.claim("w1")
    assert job is not None
    container.investigations.set_status(investigation_id, InvestigationStatus.RUNNING)
    assert container.investigations.request_cancel(investigation_id) is True
    assert run_job(container, job, "w1") is InvestigationStatus.CANCELLED


def test_cancel_queued_investigation(container: Container) -> None:
    investigation_id = enqueue(container)
    container.investigations.request_cancel(investigation_id)
    row = container.investigations.get(investigation_id)
    assert row is not None and row.status == InvestigationStatus.CANCELLED.value
    assert container.queue.claim("w1") is None


def test_concurrent_execution_of_the_same_refund_runs_once(
    container: Container, db_url: str
) -> None:
    """Two approvals (from two investigations) for the same refund, executed at the same moment from
    separate threads: the insert-once operation ledger lets exactly one through."""
    from concurrent.futures import ThreadPoolExecutor

    from atlas.application.approvals import ApprovalService
    from atlas.infrastructure.repositories.approvals import ApprovalRepository

    first, second = enqueue(container, INCIDENT_A), enqueue(container, INCIDENT_A)
    drain(container)
    repo = ApprovalRepository(db_url)
    service = ApprovalService(repo, container.reader)
    refunds = [
        next(a for a in repo.list(investigation_id=i) if a["action_type"] == "simulated_refund")
        for i in (first, second)
    ]
    for approval in refunds:
        service.decide(approval["id"], approver="alice", approve=True, note=None)

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(
            pool.map(
                lambda a: service.execute(a["id"], actor="ops"),
                [refunds[0], refunds[1], refunds[0], refunds[1]],
            )
        )

    statuses = sorted({r["id"]: r["status"] for r in results}.values())
    assert statuses == ["executed", "execution_failed"]
    with session_scope(db_url) as s:
        operations = s.execute(
            text("SELECT count(*) FROM simulated_operations WHERE approval_id = ANY(:ids)"),
            {"ids": [a["id"] for a in refunds]},
        ).scalar_one()
    assert operations == 1


def test_corrupted_checkpoint_fails_visibly_and_never_reports_stale_state(
    container: Container, db_url: str
) -> None:
    """Checkpoint blobs that cannot be deserialised are never trusted: every attempt fails on load,
    the investigation ends ``failed`` with the cause recorded, and no report is produced. Recovery is
    the documented procedure (delete the thread's checkpoints and requeue), which
    ``test_lost_checkpoint_restarts_cleanly`` proves restarts cleanly."""
    investigation_id = enqueue(container, INCIDENT_A)
    drain(container)
    with session_scope(db_url) as s:
        corrupted = s.execute(
            text("UPDATE checkpoint_blobs SET blob = '\\xdeadbeef'::bytea WHERE thread_id = :i"),
            {"i": investigation_id},
        ).rowcount
        s.execute(
            text("UPDATE investigations SET status = 'queued', report = NULL WHERE id = :i"),
            {"i": investigation_id},
        )
        s.execute(text("UPDATE investigation_jobs SET status = 'queued', attempts = 0"))
    assert corrupted > 0
    drain(container)
    row = container.investigations.get(investigation_id)
    assert row is not None
    assert row.status == InvestigationStatus.FAILED.value
    assert row.error and "unexpected end of file" in row.error
    assert row.report is None
