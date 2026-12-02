"""Request/response schemas for the HTTP API (also the OpenAPI contract the UI is built on)."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, Field

from atlas.domain.investigation import WorkflowVariant


class Page[T](BaseModel):
    items: list[T]
    total: int
    limit: int
    offset: int


class IncidentOut(BaseModel):
    id: str
    slug: str
    title: str
    description: str
    service: str
    reported_at: datetime
    reported_severity: str
    tenant_id: str
    tags: list[str]
    dataset_version: str
    investigation_count: int = 0


class BudgetOverrides(BaseModel):
    """May only tighten the server's configured limits."""

    max_model_calls: int | None = Field(default=None, ge=1, le=500)
    max_total_tokens: int | None = Field(default=None, ge=1000)
    max_cost_usd: float | None = Field(default=None, gt=0, le=50)
    max_wall_seconds: int | None = Field(default=None, ge=10, le=3600)


class StartInvestigation(BaseModel):
    incident_id: str = Field(max_length=64)
    variant: WorkflowVariant = WorkflowVariant.MULTI_AGENT_RAG_CLASSIFIER
    requested_by: str = Field(default="dashboard", max_length=128)
    budget: BudgetOverrides | None = None


class InvestigationSummary(BaseModel):
    id: str
    incident_id: str
    status: str
    variant: str
    mode: str
    requested_by: str
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    error: str | None
    total_tokens: int
    total_cost_usd: Decimal | None
    cancel_requested: bool
    duration_s: float | None
    top_hypothesis: dict[str, Any] | None
    insufficient_evidence: bool | None
    is_partial: bool | None


class InvestigationDetail(InvestigationSummary):
    report: dict[str, Any] | None
    active_models: dict[str, Any]
    budget: dict[str, Any]
    correlation_id: str
    job: dict[str, Any] | None


class TraceEventOut(BaseModel):
    seq: int
    investigation_id: str
    event_type: str
    node: str | None
    agent: str | None
    task_id: str | None
    attempt: int
    ts: datetime
    duration_ms: float | None
    status: str
    provider: str | None
    model: str | None
    input_tokens: int | None
    output_tokens: int | None
    cost_usd: Decimal | None
    payload: dict[str, Any]


class EvidenceOut(BaseModel):
    investigation_id: str
    evidence_id: str
    kind: str
    source: str
    summary: str
    excerpt: str | None
    collected_by: str
    metadata: dict[str, Any]
    collected_at: datetime


class ApprovalDecision(BaseModel):
    approver: str = Field(min_length=1, max_length=128)
    approve: bool
    note: str | None = Field(default=None, max_length=1000)


class ExecuteApproval(BaseModel):
    actor: str = Field(min_length=1, max_length=128)


class ApprovalOut(BaseModel):
    id: str
    investigation_id: str
    idempotency_key: str
    action_type: str
    title: str
    rationale: str
    risk: str
    parameters: dict[str, Any]
    evidence_ids: list[str]
    status: str
    requested_at: datetime
    decided_by: str | None
    decided_at: datetime | None
    decision_note: str | None
    execution_result: dict[str, Any] | None
    executed_at: datetime | None


class RetrievalRequest(BaseModel):
    text: str = Field(min_length=2, max_length=500)
    k: int = Field(default=5, ge=1, le=20)
    doc_types: list[str] | None = None
    service: str | None = None
    mode: str = Field(default="hybrid", pattern="^(hybrid|lexical|vector)$")


class IngestDocument(BaseModel):
    filename: str = Field(pattern=r"^[A-Za-z0-9._\-]{1,120}\.(md|txt|json)$")
    content: str = Field(min_length=1, max_length=200_000)


class ErrorBody(BaseModel):
    code: str
    message: str
