from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends

from atlas.application.approvals import ApprovalService
from atlas.infrastructure.repositories.approvals import ApprovalRepository
from atlas_api.deps import get_container, require_write_token
from atlas_api.schemas import ApprovalDecision, ApprovalOut, ExecuteApproval

router = APIRouter(prefix="/api/v1", tags=["approvals"])


def _repo() -> ApprovalRepository:
    return ApprovalRepository(get_container().settings.database_url)


def _service() -> ApprovalService:
    return ApprovalService(_repo(), get_container().reader)


@router.get("/approvals", response_model=list[ApprovalOut])
def list_approvals(
    investigation_id: str | None = None, status: str | None = None
) -> list[dict[str, Any]]:
    return _repo().list(investigation_id=investigation_id, status=status)


@router.post(
    "/approvals/{approval_id}/decision",
    response_model=ApprovalOut,
    dependencies=[Depends(require_write_token)],
)
def decide(approval_id: str, body: ApprovalDecision) -> dict[str, Any]:
    """Record a human decision. Approval authorises execution; it does not execute."""
    return _service().decide(
        approval_id, approver=body.approver, approve=body.approve, note=body.note
    )


@router.post(
    "/approvals/{approval_id}/execute",
    response_model=ApprovalOut,
    dependencies=[Depends(require_write_token)],
)
def execute(approval_id: str, body: ExecuteApproval) -> dict[str, Any]:
    """Run an approved (simulated) action. Parameters are re-verified first; idempotent."""
    return _service().execute(approval_id, actor=body.actor)


@router.get("/audit")
def audit(subject_id: str | None = None) -> list[dict[str, Any]]:
    return _repo().audit_entries(subject_id)
