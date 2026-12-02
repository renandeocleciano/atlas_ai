"""Specialist agents: telemetry, transaction and retrieval.

Each specialist (1) gathers data through its allowlisted tools, (2) runs deterministic analysers
to produce FACT findings, and (3) optionally asks a model to propose HYPOTHESES that explain those
facts. A model failure loses hypotheses, never facts.
"""

from __future__ import annotations

import time
from typing import Any

from atlas.agents.contracts import AgentResult, AgentTask, ExecutionMetadata, InterpretationOutput
from atlas.agents.prompts import interpret_prompt, system_prompt
from atlas.agents.runtime import CallStats, WorkflowDeps, call_model
from atlas.application.tools import invoke_tool
from atlas.application.tracing import TraceEvent, TraceEventType
from atlas.domain.analysis import Observation
from atlas.domain.analysis.events import analyze_event_ordering
from atlas.domain.analysis.payments import (
    analyze_ledger,
    analyze_payment_attempts,
    analyze_payment_events,
)
from atlas.domain.analysis.telemetry import (
    analyze_logs,
    analyze_metrics,
    analyze_spans,
    build_timeline,
)
from atlas.domain.evidence import Confidence, Finding, StatementKind
from atlas.model_gateway.types import BudgetExceededError, ModelError, ModelRequest, TaskType
from atlas.shared.observability import get_logger

log = get_logger(__name__)


def _facts(agent: str, observations: list[Observation]) -> list[Finding]:
    return [
        Finding(
            code=o.code,
            kind=StatementKind.FACT,
            statement=o.statement,
            evidence_ids=o.evidence_ids,
            confidence=Confidence.HIGH,  # Computed, not inferred.
            agent=agent,
            details=o.details,
        )
        for o in observations
    ]


def _interpret(
    deps: WorkflowDeps,
    state: dict[str, Any],
    agent: str,
    facts: list[Finding],
    samples: list[tuple[str, str]],
    stats: CallStats,
    errors: list[str],
) -> tuple[list[Finding], dict[str, Any] | None, bool]:
    """Ask the model for hypotheses. Returns (hypotheses, provenance, budget_exhausted)."""
    if not facts:
        return [], None, False
    fact_dicts = [f.model_dump(mode="json") for f in facts]
    request = ModelRequest(
        task=TaskType.INTERPRET_EVIDENCE,
        system=system_prompt(f"{agent} specialist"),
        prompt=interpret_prompt(agent, state["incident"], fact_dicts, samples),
        context={"agent": agent, "facts": fact_dicts},
        max_output_tokens=1500,
    )
    try:
        output, result = call_model(
            deps,
            investigation_id=state["investigation_id"],
            agent=agent,
            node=agent,
            request=request,
            schema=InterpretationOutput,
            stats=stats,
        )
    except BudgetExceededError as exc:
        errors.append(f"budget: {exc}")
        return [], None, True
    except ModelError as exc:
        if exc.retryable:
            raise  # Let the job retry; the checkpoint keeps sibling results.
        errors.append(f"interpretation failed ({exc.code}): {exc}"[:500])
        return [], None, False
    hypotheses = [
        Finding(
            code=h.code,
            kind=StatementKind.HYPOTHESIS,
            statement=h.statement,
            evidence_ids=h.supporting_evidence_ids,
            confidence=h.confidence,
            agent=agent,
            details={
                "category": h.category.value,
                "contradicting_evidence_ids": h.contradicting_evidence_ids,
            },
        )
        for h in output.hypotheses
    ]
    provenance = {"step": f"{agent}.interpret", "provider": result.provider, "model": result.model}
    return hypotheses, provenance, False


def _finish(
    deps: WorkflowDeps,
    state: dict[str, Any],
    agent: str,
    task: AgentTask,
    started: float,
    findings: list[Finding],
    evidence_ids: list[str],
    stats: CallStats,
    errors: list[str],
    provenance: dict[str, Any] | None,
    budget_exhausted: bool,
    extras: dict[str, Any] | None = None,
    notes: list[str] | None = None,
) -> dict[str, Any]:
    ctx = deps.tool_context(state["investigation_id"], state["incident_id"])
    result = AgentResult(
        agent=agent,
        task_id=task.task_id,
        round=task.round,
        findings=findings,
        evidence_ids=sorted(set(evidence_ids)),
        errors=errors,
        notes=notes or [],
        extras=extras or {},
        metadata=ExecutionMetadata(
            duration_ms=(time.perf_counter() - started) * 1000,
            model_calls=stats.calls,
            tool_calls=ctx.calls,
            input_tokens=stats.input_tokens,
            output_tokens=stats.output_tokens,
            cost_usd=None if stats.cost is None else str(stats.cost),
            provider=stats.provider,
            model=stats.model,
            attempt=deps.attempt,
        ),
    )
    update: dict[str, Any] = {
        "agent_results": [result.model_dump(mode="json")],
        "evidence_ids": sorted(set(evidence_ids)),
    }
    if provenance:
        update["provenance"] = [provenance]
    if budget_exhausted:
        update["budget_exhausted"] = True
    return update


def telemetry_agent(deps: WorkflowDeps, state: dict[str, Any]) -> dict[str, Any]:
    started = time.perf_counter()
    task = AgentTask.model_validate(state["task"])
    ctx = deps.tool_context(state["investigation_id"], state["incident_id"])
    logs = invoke_tool(ctx, "telemetry", "search_logs", {"limit": 5000}, task_id=task.task_id)
    spans = invoke_tool(ctx, "telemetry", "get_trace_spans", {"limit": 5000}, task_id=task.task_id)
    metrics = invoke_tool(ctx, "telemetry", "get_metrics", {"limit": 2000}, task_id=task.task_id)
    notes = [f"{r.tool} truncated at limit" for r in (logs, spans, metrics) if r.truncated]

    observations = analyze_logs(logs.raw) + analyze_spans(spans.raw) + analyze_metrics(metrics.raw)
    facts = _facts("telemetry", observations)
    timeline = [
        {
            "ts": item.ts.isoformat(),
            "description": item.description,
            "evidence_ids": [item.evidence_id],
            "source": item.source,
        }
        for item in build_timeline(logs.raw, spans.raw)
    ]
    samples = [
        (log.evidence_id, f"{log.level} {log.event}: {log.message}")
        for log in logs.raw
        if log.level in {"WARN", "ERROR"}
    ][:20]
    stats, errors = CallStats(), list[str]()
    hypotheses, provenance, exhausted = _interpret(
        deps, state, "telemetry", facts, samples, stats, errors
    )
    evidence = [e.id for r in (logs, spans, metrics) for e in r.evidence]
    return _finish(
        deps,
        state,
        "telemetry",
        task,
        started,
        facts + hypotheses,
        evidence,
        stats,
        errors,
        provenance,
        exhausted,
        extras={"timeline": timeline},
        notes=notes,
    )


def transaction_agent(deps: WorkflowDeps, state: dict[str, Any]) -> dict[str, Any]:
    started = time.perf_counter()
    task = AgentTask.model_validate(state["task"])
    ctx = deps.tool_context(state["investigation_id"], state["incident_id"])
    payments = invoke_tool(ctx, "transaction", "get_payment_attempts", {}, task_id=task.task_id)
    ledger = invoke_tool(ctx, "transaction", "get_ledger_entries", {}, task_id=task.task_id)
    events = invoke_tool(ctx, "transaction", "get_domain_events", {}, task_id=task.task_id)
    snapshots = invoke_tool(ctx, "transaction", "get_state_snapshots", {}, task_id=task.task_id)

    payment_events = [e for e in events.raw if e.aggregate_type == "payment"]
    other_events = [e for e in events.raw if e.aggregate_type != "payment"]
    observations = (
        analyze_payment_attempts(payments.raw)
        + analyze_ledger(ledger.raw, payments.raw)
        + analyze_payment_events(payment_events)
        + analyze_event_ordering(
            other_events,
            [
                (s.aggregate_type, s.aggregate_id, s.observed_state, s.evidence_id)
                for s in snapshots.raw
            ],
        )
    )
    # Consistent read models are useful context for the analysers but are not findings.
    observations = [o for o in observations if o.code != "STATE_CONSISTENT"]
    facts = _facts("transaction", observations)
    samples = [
        (p.evidence_id, f"{p.order_id} {p.status} key={p.idempotency_key} ref={p.provider_ref}")
        for p in payments.raw
    ][:20]
    stats, errors = CallStats(), list[str]()
    hypotheses, provenance, exhausted = _interpret(
        deps, state, "transaction", facts, samples, stats, errors
    )
    evidence = [e.id for r in (payments, ledger, events, snapshots) for e in r.evidence]
    return _finish(
        deps,
        state,
        "transaction",
        task,
        started,
        facts + hypotheses,
        evidence,
        stats,
        errors,
        provenance,
        exhausted,
    )


def retrieval_agent(deps: WorkflowDeps, state: dict[str, Any]) -> dict[str, Any]:
    """Search documentation. Returns documents as evidence, never as facts about production."""
    started = time.perf_counter()
    task = AgentTask.model_validate(state["task"])
    ctx = deps.tool_context(state["investigation_id"], state["incident_id"])
    queries = task.retrieval_queries or [state["incident"]["title"]]
    documents: dict[str, dict[str, Any]] = {}
    notes: list[str] = []
    errors: list[str] = []
    for query in queries[:4]:
        q_started = time.perf_counter()
        try:
            result = invoke_tool(
                ctx,
                "retrieval",
                "search_documents",
                {"query": query[:300], "k": 5},
                task_id=task.task_id,
            )
        except Exception as exc:  # Retrieval failure degrades the report; it does not stop it.
            errors.append(f"retrieval failed for '{query[:80]}': {type(exc).__name__}: {exc}"[:400])
            continue
        deps.recorder.record(
            TraceEvent(
                investigation_id=state["investigation_id"],
                event_type=TraceEventType.RETRIEVAL,
                agent="retrieval",
                task_id=task.task_id,
                duration_ms=(time.perf_counter() - q_started) * 1000,
                payload={
                    "query": query,
                    "results": [
                        {
                            "evidence_id": e.id,
                            "score": e.metadata.get("score"),
                            "lexical_rank": e.metadata.get("lexical_rank"),
                            "vector_rank": e.metadata.get("vector_rank"),
                            "flagged": e.metadata.get("flagged_instructions"),
                        }
                        for e in result.evidence
                    ],
                },
            )
        )
        for chunk in result.raw:
            if chunk.evidence_id in documents:
                continue
            if chunk.flagged_instructions:
                notes.append(
                    f"{chunk.evidence_id} ({chunk.source_path}) contains instruction-like text "
                    f"{chunk.flagged_instructions}; kept as evidence, excluded from support."
                )
            documents[chunk.evidence_id] = {
                "evidence_id": chunk.evidence_id,
                "title": chunk.title,
                "section": chunk.section,
                "source_path": chunk.source_path,
                "doc_type": chunk.doc_type,
                "version": chunk.version,
                "excerpt": chunk.content[:700],
                "score": chunk.score,
                "lexical_rank": chunk.lexical_rank,
                "vector_rank": chunk.vector_rank,
                "matched_terms": chunk.matched_terms,
                "flagged_instructions": chunk.flagged_instructions,
                "status": chunk.status,
                "query": query,
            }
    return _finish(
        deps,
        state,
        "retrieval",
        task,
        started,
        [],
        list(documents),
        CallStats(),
        errors,
        None,
        False,
        extras={"documents": list(documents.values()), "queries": queries},
        notes=notes,
    )
