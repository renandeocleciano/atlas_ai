"""Human approval of remediation actions.

A recommendation is not an authorisation. An action can only run after an explicit decision by a
named human, and it runs at most once per idempotency key.
"""

from __future__ import annotations

from enum import StrEnum


class ApprovalStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXECUTED = "executed"
    EXECUTION_FAILED = "execution_failed"


_ALLOWED: dict[ApprovalStatus, frozenset[ApprovalStatus]] = {
    ApprovalStatus.PENDING: frozenset({ApprovalStatus.APPROVED, ApprovalStatus.REJECTED}),
    ApprovalStatus.APPROVED: frozenset({ApprovalStatus.EXECUTED, ApprovalStatus.EXECUTION_FAILED}),
}


class ApprovalTransitionError(ValueError):
    pass


def approval_transition(current: ApprovalStatus, target: ApprovalStatus) -> ApprovalStatus:
    if target not in _ALLOWED.get(current, frozenset()):
        raise ApprovalTransitionError(f"cannot move approval from {current} to {target}")
    return target
