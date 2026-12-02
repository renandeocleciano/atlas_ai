"""Starting investigations: validation and budget defaults, then enqueue."""

from __future__ import annotations

from typing import Any, Protocol

from atlas.application.ports import IncidentDataReader
from atlas.domain.investigation import WorkflowVariant
from atlas.shared.config import Settings


class InvestigationCreator(Protocol):
    def create(
        self,
        *,
        incident_id: str,
        variant: WorkflowVariant,
        mode: str,
        requested_by: str,
        max_attempts: int,
        budget: dict[str, Any],
    ) -> Any: ...


class IncidentNotFoundError(LookupError):
    pass


def start_investigation(
    repo: InvestigationCreator,
    reader: IncidentDataReader,
    settings: Settings,
    *,
    incident_ref: str,
    variant: WorkflowVariant,
    requested_by: str,
    budget_overrides: dict[str, Any] | None = None,
) -> Any:
    incident = reader.get_incident(incident_ref)
    if incident is None:
        raise IncidentNotFoundError(incident_ref)
    budget = {
        "max_model_calls": settings.max_model_calls,
        "max_total_tokens": settings.max_total_tokens,
        "max_cost_usd": settings.max_cost_usd,
        "max_wall_seconds": settings.max_wall_seconds,
    }
    for key, value in (budget_overrides or {}).items():
        # Overrides may only tighten the configured limits, never loosen them.
        if key in budget and value is not None:
            budget[key] = min(budget[key], value)
    return repo.create(
        incident_id=incident.id,
        variant=variant,
        mode=settings.mode.value,
        requested_by=requested_by,
        max_attempts=settings.job_max_attempts,
        budget=budget,
    )
