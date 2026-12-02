"""Structured output of the incident classifier (baseline or fine-tuned)."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from atlas.domain.incidents import IncidentCategory, Severity


class IncidentClassification(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category: IncidentCategory
    severity: Severity
    suspected_subsystem: str = Field(max_length=80)
    explanation: str = Field(max_length=600)
    uncertainty_indicators: list[str] = Field(default_factory=list, max_length=8)
    needs_more_evidence: bool


class ClassificationOutcome(BaseModel):
    """A classification plus where it came from. ``backend`` is never guessed."""

    classification: IncidentClassification | None
    backend: str  # tfidf | llm-base | llm-finetuned | mlx-lora | none
    model: str | None
    valid_output: bool
    error: str | None = None
