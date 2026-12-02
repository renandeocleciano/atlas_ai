"""The trace event contract: the single record type behind the agent trace explorer."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field

from atlas.shared.clock import utc_now


class TraceEventType(StrEnum):
    NODE_STARTED = "node_started"
    NODE_COMPLETED = "node_completed"
    NODE_FAILED = "node_failed"
    TOOL_CALL = "tool_call"
    MODEL_CALL = "model_call"
    RETRIEVAL = "retrieval"
    GROUNDING = "grounding"
    STATE_TRANSITION = "state_transition"
    BUDGET = "budget"
    RETRY = "retry"


class TraceEvent(BaseModel):
    investigation_id: str
    event_type: TraceEventType
    node: str | None = None
    agent: str | None = None
    task_id: str | None = None
    attempt: int = 1
    ts: datetime = Field(default_factory=utc_now)
    duration_ms: float | None = None
    status: str = "ok"
    provider: str | None = None
    model: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    cost_usd: Decimal | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
