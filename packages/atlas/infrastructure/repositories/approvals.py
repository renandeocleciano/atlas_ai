from __future__ import annotations

import builtins
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from atlas.application.approvals import ApprovalProposal
from atlas.domain.approvals import ApprovalStatus
from atlas.infrastructure.db import session_scope
from atlas.infrastructure.orm import (
    ApprovalRequestRow,
    AuditLogRow,
    InvestigationRow,
    SimulatedOperationRow,
)
from atlas.shared.clock import utc_now


def approval_dict(row: ApprovalRequestRow) -> dict[str, Any]:
    return {
        "id": row.id,
        "investigation_id": row.investigation_id,
        "idempotency_key": row.idempotency_key,
        "action_type": row.action_type,
        "title": row.title,
        "rationale": row.rationale,
        "risk": row.risk,
        "parameters": row.parameters,
        "evidence_ids": row.evidence_ids,
        "status": row.status,
        "requested_at": row.requested_at,
        "decided_by": row.decided_by,
        "decided_at": row.decided_at,
        "decision_note": row.decision_note,
        "execution_result": row.execution_result,
        "executed_at": row.executed_at,
    }


class ApprovalRepository:
    def __init__(self, database_url: str) -> None:
        self._url = database_url

    def create_many(self, proposals: list[ApprovalProposal]) -> int:
        if not proposals:
            return 0
        stmt = (
            insert(ApprovalRequestRow)
            .values(
                [
                    {
                        "id": p.id,
                        "investigation_id": p.investigation_id,
                        "idempotency_key": p.idempotency_key,
                        "action_type": p.action_type.value,
                        "title": p.title,
                        "rationale": p.rationale,
                        "risk": p.risk,
                        "parameters": p.parameters,
                        "evidence_ids": p.evidence_ids,
                        "status": ApprovalStatus.PENDING.value,
                    }
                    for p in proposals
                ]
            )
            .on_conflict_do_nothing(index_elements=["idempotency_key"])
        )
        with session_scope(self._url) as s:
            return int(s.execute(stmt).rowcount or 0)  # type: ignore[attr-defined]

    def get(self, approval_id: str) -> dict[str, Any] | None:
        with session_scope(self._url) as s:
            row = s.get(ApprovalRequestRow, approval_id)
            return approval_dict(row) if row else None

    def list(
        self, *, investigation_id: str | None = None, status: str | None = None
    ) -> list[dict[str, Any]]:
        q = select(ApprovalRequestRow).order_by(ApprovalRequestRow.requested_at.desc())
        if investigation_id:
            q = q.where(ApprovalRequestRow.investigation_id == investigation_id)
        if status:
            q = q.where(ApprovalRequestRow.status == status)
        with session_scope(self._url) as s:
            return [approval_dict(r) for r in s.scalars(q.limit(200))]

    def update_status(self, approval_id: str, status: ApprovalStatus, **fields: Any) -> None:
        with session_scope(self._url) as s:
            row = s.get(ApprovalRequestRow, approval_id, with_for_update=True)
            if row is None:
                raise KeyError(approval_id)
            row.status = status.value
            if status in {ApprovalStatus.APPROVED, ApprovalStatus.REJECTED}:
                row.decided_at = utc_now()
            if status in {ApprovalStatus.EXECUTED, ApprovalStatus.EXECUTION_FAILED}:
                row.executed_at = utc_now()
            for key, value in fields.items():
                setattr(row, key, value)

    def record_execution(
        self, approval: dict[str, Any], operation_key: str, result: dict[str, Any]
    ) -> tuple[str, dict[str, Any]]:
        """Insert once per operation key (the column keeps its original name). A repeat, including
        a concurrent one, gets the first execution's owner and result."""
        with session_scope(self._url) as s:
            s.execute(
                insert(SimulatedOperationRow)
                .values(
                    idempotency_key=operation_key,
                    approval_id=approval["id"],
                    action_type=approval["action_type"],
                    parameters=approval["parameters"],
                    result=result,
                )
                .on_conflict_do_nothing(index_elements=["idempotency_key"])
            )
            row = s.get(SimulatedOperationRow, operation_key)
            assert row is not None
            return str(row.approval_id), dict(row.result)

    def audit(self, actor: str, action: str, subject_id: str, details: dict[str, Any]) -> None:
        with session_scope(self._url) as s:
            s.add(
                AuditLogRow(
                    actor=actor,
                    action=action,
                    subject_type="approval",
                    subject_id=subject_id,
                    details=details,
                )
            )

    def incident_id_for(self, investigation_id: str) -> str | None:
        with session_scope(self._url) as s:
            return s.scalar(
                select(InvestigationRow.incident_id).where(InvestigationRow.id == investigation_id)
            )

    def audit_entries(
        self, subject_id: str | None = None, limit: int = 200
    ) -> builtins.list[dict[str, Any]]:
        q = select(AuditLogRow).order_by(AuditLogRow.seq.desc()).limit(limit)
        if subject_id:
            q = q.where(AuditLogRow.subject_id == subject_id)
        with session_scope(self._url) as s:
            return [
                {
                    "seq": r.seq,
                    "ts": r.ts,
                    "actor": r.actor,
                    "action": r.action,
                    "subject_type": r.subject_type,
                    "subject_id": r.subject_id,
                    "details": r.details,
                }
                for r in s.scalars(q)
            ]
