"""Workflow runtime: dependencies, node wrapping, model calls with tracing.

Dependencies are *not* part of the LangGraph state (they are not serialisable). The graph is
built with a :class:`WorkflowDeps` instance captured in closures, so a resumed workflow simply
builds a fresh graph with fresh dependencies and continues from the checkpointed state.
"""

from __future__ import annotations

import functools
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, TypeVar

from pydantic import BaseModel

from atlas.application.ports import (
    CancellationProbe,
    DocumentSearch,
    IncidentClassifier,
    IncidentDataReader,
    TraceRecorder,
)
from atlas.application.tools import ToolContext
from atlas.application.tracing import TraceEvent, TraceEventType
from atlas.domain.evidence import Evidence
from atlas.model_gateway.budget import Budget
from atlas.model_gateway.gateway import CallRecord, ModelGateway
from atlas.model_gateway.types import BudgetExceededError, ModelRequest, ModelResult
from atlas.shared.observability import get_logger, get_tracer

log = get_logger(__name__)
tracer = get_tracer(__name__)

T = TypeVar("T", bound=BaseModel)


class InvestigationCancelledError(Exception):
    pass


EvidenceLookup = Callable[[str, list[str]], dict[str, Evidence]]


@dataclass
class WorkflowDeps:
    reader: IncidentDataReader
    recorder: TraceRecorder
    gateway: ModelGateway
    budget: Budget
    search: DocumentSearch | None = None
    classifier: IncidentClassifier | None = None
    cancel_probe: CancellationProbe | None = None
    evidence_lookup: EvidenceLookup | None = None
    attempt: int = 1
    max_rounds: int = 2
    max_tool_calls: int = 60
    _tool_contexts: dict[str, ToolContext] = field(default_factory=dict)

    def tool_context(self, investigation_id: str, incident_id: str) -> ToolContext:
        key = investigation_id
        if key not in self._tool_contexts:
            self._tool_contexts[key] = ToolContext(
                investigation_id=investigation_id,
                incident_id=incident_id,
                reader=self.reader,
                recorder=self.recorder,
                search=self.search,
                max_calls=self.max_tool_calls,
            )
        return self._tool_contexts[key]


@dataclass
class CallStats:
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost: Decimal | None = Decimal(0)
    provider: str | None = None
    model: str | None = None

    def add(self, result: ModelResult) -> None:
        self.calls += 1
        self.input_tokens += result.usage.input_tokens
        self.output_tokens += result.usage.output_tokens
        if self.cost is not None:
            self.cost = None if result.cost_usd is None else self.cost + result.cost_usd
        self.provider, self.model = result.provider, result.model


def model_call_observer(
    deps: WorkflowDeps, investigation_id: str, agent: str, node: str
) -> Callable[[CallRecord], None]:
    """Record every provider attempt as a ``model_call`` trace event."""

    def observe(record: CallRecord) -> None:
        deps.recorder.record(
            TraceEvent(
                investigation_id=investigation_id,
                event_type=TraceEventType.MODEL_CALL,
                node=node,
                agent=agent,
                attempt=record.attempt,
                duration_ms=record.latency_ms,
                status=record.status,
                provider=record.provider,
                model=record.model,
                input_tokens=record.usage.input_tokens,
                output_tokens=record.usage.output_tokens,
                cost_usd=record.cost_usd,
                payload={
                    "task": record.task.value,
                    "error": record.error,
                    "fallback_from": record.fallback_from,
                    "prompt_chars": record.prompt_chars,
                },
            )
        )

    return observe


def call_model[T: BaseModel](
    deps: WorkflowDeps,
    *,
    investigation_id: str,
    agent: str,
    node: str,
    request: ModelRequest,
    schema: type[T],
    stats: CallStats | None = None,
) -> tuple[T, ModelResult]:
    """Call the gateway, trace every attempt, and return the validated output."""
    request.response_schema = schema

    observe = model_call_observer(deps, investigation_id, agent, node)

    try:
        result = deps.gateway.generate(request, budget=deps.budget, observer=observe)
    except BudgetExceededError as exc:
        # The refused call never reaches a provider, so it leaves no model_call event; record why.
        deps.recorder.record(
            TraceEvent(
                investigation_id=investigation_id,
                event_type=TraceEventType.BUDGET,
                node=node,
                agent=agent,
                status="exhausted",
                payload={
                    "task": request.task.value,
                    "reason": str(exc),
                    "usage": deps.budget.snapshot(),
                },
            )
        )
        raise
    if stats is not None:
        stats.add(result)
    assert isinstance(result.parsed, schema)
    return result.parsed, result


def check_cancelled(deps: WorkflowDeps, investigation_id: str) -> None:
    if deps.cancel_probe is not None and deps.cancel_probe.is_cancel_requested(investigation_id):
        raise InvestigationCancelledError(investigation_id)


NodeFn = Callable[[dict[str, Any]], dict[str, Any]]


def traced_node(
    name: str, deps: WorkflowDeps, agent: str | None = None
) -> Callable[[NodeFn], NodeFn]:
    """Wrap a node: cancellation check, OpenTelemetry span, start/complete/fail trace events."""

    def decorate(fn: NodeFn) -> NodeFn:
        @functools.wraps(fn)
        def wrapper(state: dict[str, Any]) -> dict[str, Any]:
            investigation_id = state["investigation_id"]
            task_id = (state.get("task") or {}).get("task_id")
            check_cancelled(deps, investigation_id)
            deps.recorder.record(
                TraceEvent(
                    investigation_id=investigation_id,
                    event_type=TraceEventType.NODE_STARTED,
                    node=name,
                    agent=agent,
                    task_id=task_id,
                    attempt=deps.attempt,
                )
            )
            started = time.perf_counter()
            with tracer.start_as_current_span(f"node.{name}", attributes={"atlas.node": name}):
                try:
                    update = fn(state)
                except Exception as exc:
                    deps.recorder.record(
                        TraceEvent(
                            investigation_id=investigation_id,
                            event_type=TraceEventType.NODE_FAILED,
                            node=name,
                            agent=agent,
                            task_id=task_id,
                            attempt=deps.attempt,
                            duration_ms=(time.perf_counter() - started) * 1000,
                            status="error",
                            payload={"error": f"{type(exc).__name__}: {exc}"[:2000]},
                        )
                    )
                    raise
            deps.recorder.record(
                TraceEvent(
                    investigation_id=investigation_id,
                    event_type=TraceEventType.NODE_COMPLETED,
                    node=name,
                    agent=agent,
                    task_id=task_id,
                    attempt=deps.attempt,
                    duration_ms=(time.perf_counter() - started) * 1000,
                    payload={"keys": sorted(update.keys())},
                )
            )
            return update

        return wrapper

    return decorate
