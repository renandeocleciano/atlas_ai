"""Investigation lifecycle as an explicit state machine.

Status changes go through :func:`transition` so that impossible moves (for example a completed
investigation becoming ``running`` again) fail loudly instead of silently corrupting history.
"""

from __future__ import annotations

from enum import StrEnum


class InvestigationStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    # The workflow ran but stopped early because a budget (tokens, cost, calls, time) ran out. The
    # partial report is still produced and marked as such.
    BUDGET_EXHAUSTED = "budget_exhausted"


TERMINAL_STATUSES = frozenset(
    {
        InvestigationStatus.COMPLETED,
        InvestigationStatus.FAILED,
        InvestigationStatus.CANCELLED,
        InvestigationStatus.BUDGET_EXHAUSTED,
    }
)

_ALLOWED: dict[InvestigationStatus, frozenset[InvestigationStatus]] = {
    InvestigationStatus.QUEUED: frozenset(
        {InvestigationStatus.RUNNING, InvestigationStatus.CANCELLED}
    ),
    InvestigationStatus.RUNNING: frozenset(
        {
            InvestigationStatus.COMPLETED,
            InvestigationStatus.FAILED,
            InvestigationStatus.CANCELLED,
            InvestigationStatus.BUDGET_EXHAUSTED,
            # A worker crashed or its lease expired: the job goes back to the queue and resumes
            # from its last checkpoint.
            InvestigationStatus.QUEUED,
        }
    ),
}


class InvalidTransitionError(ValueError):
    pass


def transition(current: InvestigationStatus, target: InvestigationStatus) -> InvestigationStatus:
    if target not in _ALLOWED.get(current, frozenset()):
        raise InvalidTransitionError(f"cannot move investigation from {current} to {target}")
    return target


class WorkflowVariant(StrEnum):
    """Investigation configurations compared by the evaluation harness."""

    MULTI_AGENT_RAG_CLASSIFIER = "multi_agent_rag_classifier"
    MULTI_AGENT_RAG = "multi_agent_rag"
    MULTI_AGENT_NO_VALIDATION = "multi_agent_no_validation"
    SINGLE_AGENT_RAG = "single_agent_rag"
    SINGLE_AGENT = "single_agent"
