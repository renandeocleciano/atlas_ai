from __future__ import annotations

import pytest

from atlas.domain.approvals import ApprovalStatus, ApprovalTransitionError, approval_transition
from atlas.domain.evidence import Confidence, Finding, StatementKind, ground_findings
from atlas.domain.investigation import (
    InvalidTransitionError,
    InvestigationStatus,
    transition,
)


def finding(code: str, kind: StatementKind, ids: list[str]) -> Finding:
    return Finding(
        code=code,
        kind=kind,
        statement=code,
        evidence_ids=ids,
        confidence=Confidence.MEDIUM,
        agent="test",
    )


def test_fabricated_citation_rejects_whole_finding() -> None:
    known = {"log:1", "payment:2"}
    result = ground_findings([finding("H", StatementKind.HYPOTHESIS, ["log:1", "log:999"])], known)
    assert result.accepted == []
    assert result.issues[0].problem == "unknown_evidence"


def test_claim_without_evidence_rejected() -> None:
    result = ground_findings([finding("H", StatementKind.HYPOTHESIS, [])], {"log:1"})
    assert result.issues[0].problem == "no_evidence"


def test_fact_cannot_rest_on_documentation_alone() -> None:
    known = {"doc:c1", "log:1"}
    result = ground_findings([finding("F", StatementKind.FACT, ["doc:c1"])], known)
    assert result.issues[0].problem == "fact_without_observation"
    ok = ground_findings([finding("H", StatementKind.HYPOTHESIS, ["doc:c1"])], known)
    assert len(ok.accepted) == 1  # Documentation may support a hypothesis.


def test_unsupported_rate() -> None:
    known = {"log:1"}
    result = ground_findings(
        [finding("A", StatementKind.FACT, ["log:1"]), finding("B", StatementKind.FACT, ["log:2"])],
        known,
    )
    assert result.unsupported_rate == 0.5


def test_investigation_state_machine() -> None:
    assert transition(InvestigationStatus.QUEUED, InvestigationStatus.RUNNING)
    assert transition(InvestigationStatus.RUNNING, InvestigationStatus.QUEUED)  # crash -> requeue
    with pytest.raises(InvalidTransitionError):
        transition(InvestigationStatus.COMPLETED, InvestigationStatus.RUNNING)
    with pytest.raises(InvalidTransitionError):
        transition(InvestigationStatus.QUEUED, InvestigationStatus.COMPLETED)


def test_approval_cannot_execute_without_approval() -> None:
    with pytest.raises(ApprovalTransitionError):
        approval_transition(ApprovalStatus.PENDING, ApprovalStatus.EXECUTED)
    with pytest.raises(ApprovalTransitionError):
        approval_transition(ApprovalStatus.REJECTED, ApprovalStatus.EXECUTED)
    assert approval_transition(ApprovalStatus.APPROVED, ApprovalStatus.EXECUTED)
