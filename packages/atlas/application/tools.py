"""Typed, allowlisted, read-only tools for agents.

Design rules (see ADR-0005):

* A tool is a Python function with a Pydantic argument model (``extra="forbid"``, bounded fields).
  Models never send SQL, shell, file paths or URLs; they choose from a fixed menu.
* Each agent has an explicit allowlist. Calling anything else raises ``ToolPermissionError`` and is
  recorded in the trace.
* Every tool is bound to the investigation's incident via :class:`ToolContext`; incident IDs are
  never taken from model output, so one investigation cannot read another incident's data.
* Investigation tools are read-only. Mutating actions exist only in the approval service and run
  only after a human decision.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from atlas.application.ports import (
    DocumentSearch,
    IncidentDataReader,
    RetrievalQuery,
    TraceRecorder,
)
from atlas.application.tracing import TraceEvent, TraceEventType
from atlas.domain.evidence import Evidence, EvidenceKind
from atlas.shared.observability import redact

AgentName = Literal[
    "supervisor", "telemetry", "transaction", "retrieval", "risk", "report", "single_agent"
]


class ToolPermissionError(PermissionError):
    pass


class ToolArgumentError(ValueError):
    pass


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class NoArgs(_Args):
    pass


class SearchLogsArgs(_Args):
    service: str | None = Field(default=None, max_length=64)
    level: Literal["DEBUG", "INFO", "WARN", "ERROR", "CRITICAL"] | None = None
    event: str | None = Field(default=None, max_length=64)
    correlation_id: str | None = Field(default=None, max_length=64)
    limit: int = Field(default=200, ge=1, le=5000)


class SpanArgs(_Args):
    trace_id: str | None = Field(default=None, max_length=64)
    operation: str | None = Field(default=None, max_length=64)
    limit: int = Field(default=200, ge=1, le=5000)


class MetricArgs(_Args):
    metric: str | None = Field(default=None, max_length=64)
    limit: int = Field(default=500, ge=1, le=2000)


class OrderArgs(_Args):
    order_id: str | None = Field(default=None, max_length=64)


class EventArgs(_Args):
    aggregate_type: str | None = Field(default=None, max_length=64)
    aggregate_id: str | None = Field(default=None, max_length=64)


class SearchDocumentsArgs(_Args):
    query: str = Field(min_length=2, max_length=300)
    k: int = Field(default=5, ge=1, le=10)
    doc_types: (
        list[Literal["runbook", "api_contract", "postmortem", "architecture", "policy"]] | None
    ) = None


class ToolResult(BaseModel):
    tool: str
    records: list[dict[str, Any]]  # Redacted, JSON-ready: what a model may see.
    evidence: list[Evidence]
    truncated: bool = False
    # Unredacted domain objects for in-process deterministic analysers. Never serialised.
    raw: list[Any] = Field(default_factory=list, exclude=True)


@dataclass
class ToolContext:
    investigation_id: str
    incident_id: str
    reader: IncidentDataReader
    recorder: TraceRecorder
    search: DocumentSearch | None = None
    service: str | None = None
    calls: int = field(default=0)
    max_calls: int = 60


ToolFn = Callable[[ToolContext, Any], ToolResult]


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    args_model: type[_Args]
    fn: ToolFn
    read_only: bool = True

    def schema(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "parameters": self.args_model.model_json_schema(),
        }


def _evidence(
    kind: EvidenceKind, eid: str, source: str, summary: str, agent: str, excerpt: str | None = None
) -> Evidence:
    return Evidence(
        id=eid,
        kind=kind,
        source=source,
        summary=summary[:300],
        excerpt=(excerpt or "")[:600] or None,
        collected_by=agent,
    )


def _records(items: Sequence[Any]) -> list[dict[str, Any]]:
    """Redacted JSON records, each tagged with the evidence ID a model must cite."""
    return [
        {"evidence_id": item.evidence_id, **redact(item.model_dump(mode="json"))} for item in items
    ]


# ----------------------------------------------------------------------------- tool functions
# Each returns records (for the model / analysers) and Evidence (for the registry).


def _incident_overview(ctx: ToolContext, _: NoArgs) -> ToolResult:
    incident = ctx.reader.get_incident(ctx.incident_id)
    if incident is None:
        return ToolResult(tool="get_incident_overview", records=[], evidence=[])
    inventory = ctx.reader.data_inventory(ctx.incident_id)
    return ToolResult(
        tool="get_incident_overview",
        records=[{"incident": incident.model_dump(mode="json"), "inventory": inventory}],
        evidence=[],
    )


def _search_logs(ctx: ToolContext, args: SearchLogsArgs) -> ToolResult:
    logs = ctx.reader.list_logs(
        ctx.incident_id,
        service=args.service,
        level=args.level,
        event=args.event,
        correlation_id=args.correlation_id,
        limit=args.limit + 1,
    )
    truncated = len(logs) > args.limit
    logs = logs[: args.limit]
    ev = [
        _evidence(
            EvidenceKind.LOG,
            log.evidence_id,
            "log_entries",
            f"{log.ts.isoformat()} {log.service} {log.level} {log.event}",
            "telemetry",
            log.message,
        )
        for log in logs
    ]
    return ToolResult(
        tool="search_logs", records=_records(logs), evidence=ev, truncated=truncated, raw=list(logs)
    )


def _get_spans(ctx: ToolContext, args: SpanArgs) -> ToolResult:
    spans = ctx.reader.list_spans(
        ctx.incident_id, trace_id=args.trace_id, operation=args.operation, limit=args.limit + 1
    )
    truncated = len(spans) > args.limit
    spans = spans[: args.limit]
    ev = [
        _evidence(
            EvidenceKind.SPAN,
            s.evidence_id,
            "trace_spans",
            f"{s.service}:{s.operation} {s.status} {s.duration_ms:.0f}ms",
            "telemetry",
        )
        for s in spans
    ]
    return ToolResult(
        tool="get_trace_spans",
        records=_records(spans),
        evidence=ev,
        truncated=truncated,
        raw=list(spans),
    )


def _get_metrics(ctx: ToolContext, args: MetricArgs) -> ToolResult:
    samples = ctx.reader.list_metrics(ctx.incident_id, metric=args.metric, limit=args.limit + 1)
    truncated = len(samples) > args.limit
    samples = samples[: args.limit]
    ev = [
        _evidence(
            EvidenceKind.METRIC,
            s.evidence_id,
            "metric_samples",
            f"{s.metric}={s.value:g} at {s.ts.isoformat()}",
            "telemetry",
        )
        for s in samples
    ]
    return ToolResult(
        tool="get_metrics",
        records=_records(samples),
        evidence=ev,
        truncated=truncated,
        raw=list(samples),
    )


def _get_payments(ctx: ToolContext, args: OrderArgs) -> ToolResult:
    attempts = ctx.reader.list_payment_attempts(ctx.incident_id, order_id=args.order_id)
    ev = [
        _evidence(
            EvidenceKind.PAYMENT,
            a.evidence_id,
            "payment_transactions",
            f"payment {a.payment_id} order {a.order_id} {a.status} {a.amount} {a.currency} "
            f"key={a.idempotency_key} ref={a.provider_ref}",
            "transaction",
        )
        for a in attempts
    ]
    return ToolResult(
        tool="get_payment_attempts", records=_records(attempts), evidence=ev, raw=list(attempts)
    )


def _get_ledger(ctx: ToolContext, args: OrderArgs) -> ToolResult:
    entries = ctx.reader.list_ledger_entries(ctx.incident_id, order_id=args.order_id)
    ev = [
        _evidence(
            EvidenceKind.LEDGER,
            e.evidence_id,
            "ledger_entries",
            f"journal {e.journal_id} {e.direction} {e.account} {e.amount} {e.currency}",
            "transaction",
        )
        for e in entries
    ]
    return ToolResult(
        tool="get_ledger_entries", records=_records(entries), evidence=ev, raw=list(entries)
    )


def _get_events(ctx: ToolContext, args: EventArgs) -> ToolResult:
    events = ctx.reader.list_events(
        ctx.incident_id, aggregate_type=args.aggregate_type, aggregate_id=args.aggregate_id
    )
    ev = [
        _evidence(
            EvidenceKind.EVENT,
            e.evidence_id,
            "domain_events",
            f"{e.aggregate_type} {e.aggregate_id} v{e.aggregate_version} {e.event_type}",
            "transaction",
        )
        for e in events
    ]
    return ToolResult(
        tool="get_domain_events", records=_records(events), evidence=ev, raw=list(events)
    )


def _get_snapshots(ctx: ToolContext, _: NoArgs) -> ToolResult:
    snaps = ctx.reader.list_state_snapshots(ctx.incident_id)
    ev = [
        _evidence(
            EvidenceKind.SNAPSHOT,
            s.evidence_id,
            "state_snapshots",
            f"{s.aggregate_type} {s.aggregate_id} observed {s.observed_state}",
            "transaction",
        )
        for s in snaps
    ]
    return ToolResult(
        tool="get_state_snapshots", records=_records(snaps), evidence=ev, raw=list(snaps)
    )


def _search_documents(ctx: ToolContext, args: SearchDocumentsArgs) -> ToolResult:
    if ctx.search is None:
        return ToolResult(tool="search_documents", records=[], evidence=[])
    chunks = ctx.search.search(
        RetrievalQuery(text=args.query, k=args.k, doc_types=args.doc_types, service=None)
    )
    ev = [
        Evidence(
            id=c.evidence_id,
            kind=EvidenceKind.DOCUMENT,
            source=c.source_path,
            summary=f"{c.title} § {c.section or c.chunk_index} (v{c.version})"
            + (" [superseded]" if c.status == "superseded" else ""),
            excerpt=c.content[:600],
            collected_by="retrieval",
            metadata={
                "score": c.score,
                "lexical_rank": c.lexical_rank,
                "vector_rank": c.vector_rank,
                "matched_terms": c.matched_terms,
                "doc_type": c.doc_type,
                "flagged_instructions": c.flagged_instructions,
                "status": c.status,
                "query": args.query,
            },
        )
        for c in chunks
    ]
    return ToolResult(
        tool="search_documents",
        records=[{"evidence_id": c.evidence_id, **c.model_dump(mode="json")} for c in chunks],
        evidence=ev,
        raw=list(chunks),
    )


TOOLS: dict[str, ToolSpec] = {
    spec.name: spec
    for spec in [
        ToolSpec(
            "get_incident_overview",
            "Incident description and record counts per source.",
            NoArgs,
            _incident_overview,
        ),
        ToolSpec(
            "search_logs", "Structured application logs, filtered.", SearchLogsArgs, _search_logs
        ),
        ToolSpec("get_trace_spans", "Distributed trace spans, filtered.", SpanArgs, _get_spans),
        ToolSpec(
            "get_metrics", "Metric samples (database, pool, latency).", MetricArgs, _get_metrics
        ),
        ToolSpec(
            "get_payment_attempts",
            "Payment attempts recorded by the payment service.",
            OrderArgs,
            _get_payments,
        ),
        ToolSpec("get_ledger_entries", "Double-entry ledger postings.", OrderArgs, _get_ledger),
        ToolSpec(
            "get_domain_events",
            "Domain events with aggregate versions and processing times.",
            EventArgs,
            _get_events,
        ),
        ToolSpec("get_state_snapshots", "Consumer read-model snapshots.", NoArgs, _get_snapshots),
        ToolSpec(
            "search_documents",
            "Hybrid search over runbooks, contracts and postmortems.",
            SearchDocumentsArgs,
            _search_documents,
        ),
    ]
}

# Least privilege: each agent sees only the tools its job needs.
AGENT_PERMISSIONS: dict[str, frozenset[str]] = {
    "supervisor": frozenset({"get_incident_overview"}),
    "telemetry": frozenset({"search_logs", "get_trace_spans", "get_metrics"}),
    "transaction": frozenset(
        {"get_payment_attempts", "get_ledger_entries", "get_domain_events", "get_state_snapshots"}
    ),
    "retrieval": frozenset({"search_documents"}),
    "risk": frozenset(),
    "report": frozenset(),
    # The single-agent baseline gets every read-only tool, as a "one LLM with tools" design would.
    "single_agent": frozenset(TOOLS),
    "single_agent_no_rag": frozenset(TOOLS) - {"search_documents"},
}


def tools_for(agent: str) -> list[ToolSpec]:
    return [TOOLS[name] for name in sorted(AGENT_PERMISSIONS.get(agent, frozenset()))]


def invoke_tool(
    ctx: ToolContext,
    agent: str,
    name: str,
    raw_args: dict[str, Any] | None = None,
    *,
    task_id: str | None = None,
) -> ToolResult:
    """Validate, authorise, execute and trace one tool call."""
    started = time.perf_counter()
    status, error, result = "ok", None, None
    try:
        if name not in AGENT_PERMISSIONS.get(agent, frozenset()):
            raise ToolPermissionError(f"agent '{agent}' is not allowed to call '{name}'")
        spec = TOOLS[name]
        if not spec.read_only:
            raise ToolPermissionError(f"'{name}' is not read-only and cannot run in a workflow")
        if ctx.calls >= ctx.max_calls:
            raise ToolPermissionError(f"tool call budget exhausted ({ctx.max_calls})")
        try:
            args = spec.args_model.model_validate(raw_args or {})
        except ValidationError as exc:
            raise ToolArgumentError(f"invalid arguments for '{name}': {exc.errors()}") from exc
        ctx.calls += 1
        result = spec.fn(ctx, args)
        ctx.recorder.record_evidence(ctx.investigation_id, result.evidence)
        return result
    except (ToolPermissionError, ToolArgumentError) as exc:
        status, error = "rejected", str(exc)
        raise
    except Exception as exc:
        status, error = "error", f"{type(exc).__name__}: {exc}"
        raise
    finally:
        ctx.recorder.record(
            TraceEvent(
                investigation_id=ctx.investigation_id,
                event_type=TraceEventType.TOOL_CALL,
                agent=agent,
                task_id=task_id,
                duration_ms=(time.perf_counter() - started) * 1000,
                status=status,
                payload={
                    "tool": name,
                    "args": redact(raw_args or {}),
                    "records": len(result.records) if result else 0,
                    "evidence_ids": [e.id for e in result.evidence][:50] if result else [],
                    "truncated": bool(result and result.truncated),
                    "error": error,
                },
            )
        )
