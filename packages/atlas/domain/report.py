"""The investigation report contract.

This schema is the boundary between the workflow and every consumer (API, UI, evaluation). It is
validated with Pydantic both when the report agent produces it and when it is read back.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field

from atlas.domain.evidence import Confidence
from atlas.domain.incidents import IncidentCategory, Severity


class TimelineEntry(BaseModel):
    ts: datetime
    description: str
    evidence_ids: list[str]
    source: str


class ReportFact(BaseModel):
    code: str
    statement: str
    evidence_ids: list[str] = Field(min_length=1)


class ReportHypothesis(BaseModel):
    code: str
    statement: str
    confidence: Confidence
    supporting_evidence_ids: list[str] = Field(min_length=1)
    contradicting_evidence_ids: list[str] = Field(default_factory=list)
    category: IncidentCategory = IncidentCategory.UNKNOWN


class Citation(BaseModel):
    evidence_id: str
    source: str
    excerpt: str | None = None
    why_relevant: str


class ActionType(StrEnum):
    """Remediation actions Atlas may *propose*. All are simulated and all need human approval."""

    SIMULATED_REFUND = "simulated_refund"
    SIMULATED_TRANSACTION_REPLAY = "simulated_transaction_replay"
    SIMULATED_STATE_RECONCILIATION = "simulated_state_reconciliation"


class Recommendation(BaseModel):
    title: str
    rationale: str
    evidence_ids: list[str]
    risk: str
    requires_approval: bool
    action_type: ActionType | None = None
    parameters: dict[str, Any] = Field(default_factory=dict)


class ProvenanceEntry(BaseModel):
    """Which provider/model produced which part of the report. Never omitted."""

    step: str
    provider: str
    model: str


class InvestigationReport(BaseModel):
    incident_id: str
    investigation_id: str
    generated_at: datetime
    executive_summary: str
    classification: IncidentCategory | None
    classification_source: str | None
    assessed_severity: Severity | None
    timeline: list[TimelineEntry]
    confirmed_facts: list[ReportFact]
    hypotheses: list[ReportHypothesis]
    citations: list[Citation]
    uncertainties: list[str]
    missing_information: list[str]
    recommendations: list[Recommendation]
    rejected_claims: list[dict[str, Any]] = Field(default_factory=list)
    is_partial: bool = False
    insufficient_evidence: bool = False
    provenance: list[ProvenanceEntry]
    total_cost_usd: Decimal | None = None
    total_tokens: int = 0
