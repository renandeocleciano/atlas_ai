"""LangGraph wiring for every workflow variant.

Multi-agent::

    intake -> plan -> (Send) telemetry | transaction | retrieval -> consolidate
           -> [plan again if consolidation asked for more evidence and rounds remain]
           -> validate -> report

Single-agent baseline::

    intake -> single_agent -> report
"""

from __future__ import annotations

import functools
from typing import Any

from langgraph.graph import END, START, StateGraph

from atlas.agents.nodes import report as report_node
from atlas.agents.nodes import risk, single_agent, specialists, supervisor
from atlas.agents.runtime import WorkflowDeps, traced_node
from atlas.agents.state import InvestigationState
from atlas.domain.investigation import WorkflowVariant

SINGLE_AGENT_VARIANTS = {WorkflowVariant.SINGLE_AGENT, WorkflowVariant.SINGLE_AGENT_RAG}


def _bind(name: str, deps: WorkflowDeps, fn: Any, agent: str | None = None) -> Any:
    return traced_node(name, deps, agent)(functools.partial(fn, deps))


def build_graph(deps: WorkflowDeps, variant: WorkflowVariant, checkpointer: Any = None) -> Any:
    graph: StateGraph[Any] = StateGraph(InvestigationState)
    graph.add_node("intake", _bind("intake", deps, supervisor.intake, "supervisor"))
    graph.add_node("report", _bind("report", deps, report_node.report, "report"))
    graph.add_edge(START, "intake")
    graph.add_edge("report", END)

    if variant in SINGLE_AGENT_VARIANTS:
        graph.add_node(
            "single_agent", _bind("single_agent", deps, single_agent.single_agent, "single_agent")
        )
        graph.add_edge("intake", "single_agent")
        graph.add_edge("single_agent", "report")
        return graph.compile(checkpointer=checkpointer)

    validate = variant is not WorkflowVariant.MULTI_AGENT_NO_VALIDATION
    graph.add_node("plan", _bind("plan", deps, supervisor.plan, "supervisor"))
    graph.add_node("telemetry", _bind("telemetry", deps, specialists.telemetry_agent, "telemetry"))
    graph.add_node(
        "transaction", _bind("transaction", deps, specialists.transaction_agent, "transaction")
    )
    graph.add_node("retrieval", _bind("retrieval", deps, specialists.retrieval_agent, "retrieval"))
    graph.add_node("consolidate", _bind("consolidate", deps, supervisor.consolidate, "supervisor"))
    graph.add_edge("intake", "plan")
    graph.add_conditional_edges(
        "plan", supervisor.fan_out, ["telemetry", "transaction", "retrieval", "consolidate"]
    )
    for specialist in ("telemetry", "transaction", "retrieval"):
        graph.add_edge(specialist, "consolidate")
    targets = ["plan", "report"]
    if validate:
        graph.add_node("validate", _bind("validate", deps, risk.validate, "risk"))
        graph.add_edge("validate", "report")
        targets.append("validate")
    graph.add_conditional_edges(
        "consolidate",
        functools.partial(
            supervisor.after_consolidate, max_rounds=deps.max_rounds, validate=validate
        ),
        targets,
    )
    return graph.compile(checkpointer=checkpointer)


def initial_state(
    investigation_id: str, incident_id: str, variant: WorkflowVariant
) -> dict[str, Any]:
    return {
        "investigation_id": investigation_id,
        "incident_id": incident_id,
        "variant": variant.value,
        "agent_results": [],
        "evidence_ids": [],
        "provenance": [],
        "rejected_claims": [],
        "hypotheses": [],
        "missing_evidence": [],
        "requested_queries": [],
    }
