"""Typed contracts between agents, and between agents and models.

Agents do not exchange free text. A specialist receives an :class:`AgentTask` and returns an
:class:`AgentResult`; a model call returns one of the ``*Output`` schemas, which are validated
before anything else sees them.

Everything here is JSON-serialisable so it can live in LangGraph checkpoints.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from atlas.domain.evidence import Confidence, Finding
from atlas.domain.incidents import IncidentCategory

SpecialistName = Literal["telemetry", "transaction", "retrieval"]
SPECIALISTS: tuple[SpecialistName, ...] = ("telemetry", "transaction", "retrieval")


class AgentTask(BaseModel):
    model_config = ConfigDict(frozen=True)

    task_id: str
    agent: SpecialistName
    round: int
    objective: str = Field(max_length=400)
    retrieval_queries: list[str] = Field(default_factory=list, max_length=6)


class ExecutionMetadata(BaseModel):
    duration_ms: float = 0.0
    model_calls: int = 0
    tool_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: str | None = None
    provider: str | None = None
    model: str | None = None
    attempt: int = 1


class AgentResult(BaseModel):
    agent: str
    task_id: str
    round: int
    findings: list[Finding]
    evidence_ids: list[str]
    errors: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
    metadata: ExecutionMetadata = Field(default_factory=ExecutionMetadata)
    # Agent-specific structured extras (e.g. timeline for telemetry, documents for retrieval).
    extras: dict[str, Any] = Field(default_factory=dict)


# ---------------------------------------------------------------------- model output schemas
class _ModelOutput(BaseModel):
    """Base for anything a model returns. Unknown fields are rejected so that a response in the
    wrong shape fails validation (and gets one repair attempt) instead of silently parsing as an
    empty answer."""

    model_config = ConfigDict(extra="forbid")


class InvestigationPlanOutput(_ModelOutput):
    """Supervisor planning output. Agents and queries are bounded; nothing here grants access."""

    objectives: list[str] = Field(min_length=1, max_length=6)
    agents: list[SpecialistName] = Field(min_length=1, max_length=3)
    retrieval_queries: list[str] = Field(default_factory=list, max_length=4)
    rationale: str = Field(max_length=800)


class HypothesisDraft(_ModelOutput):
    code: str = Field(pattern=r"^[A-Z][A-Z0-9_]{2,63}$")
    statement: str = Field(max_length=600)
    category: IncidentCategory
    confidence: Confidence
    supporting_evidence_ids: list[str] = Field(min_length=1, max_length=20)
    contradicting_evidence_ids: list[str] = Field(default_factory=list, max_length=10)


class InterpretationOutput(_ModelOutput):
    hypotheses: list[HypothesisDraft] = Field(default_factory=list, max_length=5)
    open_questions: list[str] = Field(default_factory=list, max_length=5)


class ConsolidationOutput(_ModelOutput):
    hypotheses: list[HypothesisDraft] = Field(default_factory=list, max_length=5)
    missing_evidence: list[str] = Field(default_factory=list, max_length=5)
    additional_retrieval_queries: list[str] = Field(default_factory=list, max_length=3)


class Challenge(_ModelOutput):
    hypothesis_code: str
    problem: str = Field(max_length=400)
    action: Literal["downgrade", "reject", "keep"]


class ValidationOutput(_ModelOutput):
    challenges: list[Challenge] = Field(default_factory=list, max_length=10)
    assessment: str = Field(max_length=800)


class NarrativeRecommendation(_ModelOutput):
    title: str = Field(max_length=160)
    rationale: str = Field(max_length=600)
    evidence_ids: list[str] = Field(min_length=1, max_length=10)
    risk: str = Field(max_length=300)


class ReportNarrativeOutput(_ModelOutput):
    executive_summary: str = Field(max_length=1800)
    uncertainties: list[str] = Field(default_factory=list, max_length=8)
    recommendations: list[NarrativeRecommendation] = Field(default_factory=list, max_length=6)


class ToolCallRequest(_ModelOutput):
    tool: str
    arguments: dict[str, Any] = Field(default_factory=dict)


class SingleAgentStep(_ModelOutput):
    """One step of the single-agent baseline: either call tools or give the final answer."""

    thought: str = Field(max_length=600)
    tool_calls: list[ToolCallRequest] = Field(default_factory=list, max_length=4)
    final: ConsolidationOutput | None = None
    facts: list[HypothesisDraft] = Field(default_factory=list, max_length=10)
