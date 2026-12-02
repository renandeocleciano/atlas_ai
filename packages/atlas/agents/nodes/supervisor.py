"""Supervisor: intake, planning, fan-out and consolidation.

The supervisor never reads raw records. It decides *which* specialists run and with what
objectives, then merges what they return. Delegation happens through ``AgentTask`` contracts.
"""

from __future__ import annotations

from typing import Any

from langgraph.types import Send

from atlas.agents.contracts import (
    SPECIALISTS,
    AgentTask,
    ConsolidationOutput,
    InvestigationPlanOutput,
)
from atlas.agents.prompts import consolidate_prompt, plan_prompt, system_prompt
from atlas.agents.runtime import WorkflowDeps, call_model, model_call_observer
from atlas.agents.state import documents_from, facts_from, specialist_hypotheses
from atlas.application.tools import invoke_tool
from atlas.domain.investigation import WorkflowVariant
from atlas.model_gateway.types import BudgetExceededError, ModelError, ModelRequest, TaskType
from atlas.shared.ids import stable_hash


def intake(deps: WorkflowDeps, state: dict[str, Any]) -> dict[str, Any]:
    ctx = deps.tool_context(state["investigation_id"], state["incident_id"])
    overview = invoke_tool(ctx, "supervisor", "get_incident_overview", {})
    if not overview.records:
        raise LookupError(f"incident {state['incident_id']} not found")
    record = overview.records[0]
    update: dict[str, Any] = {
        "incident": record["incident"],
        "inventory": record["inventory"],
        "round": 0,
        "classification": None,
        "budget_exhausted": False,
    }
    variant = WorkflowVariant(state["variant"])
    if variant is WorkflowVariant.MULTI_AGENT_RAG_CLASSIFIER and deps.classifier is not None:
        from atlas.domain.incidents import Incident

        outcome = deps.classifier.classify(
            Incident.model_validate(record["incident"]),
            budget=deps.budget,
            observer=model_call_observer(deps, state["investigation_id"], "supervisor", "intake"),
        )
        update["classification"] = outcome.model_dump(mode="json")
        update["provenance"] = [
            {"step": "classifier", "provider": outcome.backend, "model": outcome.model or "n/a"}
        ]
    return update


def plan(deps: WorkflowDeps, state: dict[str, Any]) -> dict[str, Any]:
    round_ = state.get("round", 0) + 1
    results = state.get("agent_results", [])
    facts = facts_from(results)
    classification = (state.get("classification") or {}).get("classification")
    request = ModelRequest(
        task=TaskType.PLAN_INVESTIGATION,
        system=system_prompt("investigation supervisor"),
        prompt=plan_prompt(
            state["incident"],
            state["inventory"],
            classification,
            round_,
            facts,
            state.get("missing_evidence", []),
        ),
        context={
            "incident": state["incident"],
            "inventory": state["inventory"],
            "round": round_,
            "facts": facts,
            "requested_queries": state.get("requested_queries", []),
        },
        max_output_tokens=800,
    )
    update: dict[str, Any] = {"round": round_}
    try:
        output, result = call_model(
            deps,
            investigation_id=state["investigation_id"],
            agent="supervisor",
            node="plan",
            request=request,
            schema=InvestigationPlanOutput,
        )
        update["provenance"] = [
            {
                "step": f"supervisor.plan.r{round_}",
                "provider": result.provider,
                "model": result.model,
            }
        ]
    except BudgetExceededError:
        return {**update, "plan": None, "budget_exhausted": True}
    except ModelError as exc:
        if exc.retryable:
            raise
        # Planning is not worth failing the investigation over: run every specialist with data.
        output = InvestigationPlanOutput(
            objectives=["Fallback plan: model planning unavailable"],
            agents=list(SPECIALISTS) if round_ == 1 else ["retrieval"],
            retrieval_queries=state.get("requested_queries") or [state["incident"]["title"]],
            rationale=f"Planner failed ({exc.code}); deterministic fallback used.",
        )
    agents = list(dict.fromkeys(output.agents))
    if round_ > 1 and state.get("requested_queries"):
        # Follow-up rounds exist to close documented gaps; queries come from consolidation.
        queries = state["requested_queries"]
    else:
        queries = output.retrieval_queries or [state["incident"]["title"]]
    tasks = [
        AgentTask(
            task_id=f"task_{stable_hash(state['investigation_id'], str(round_), agent, length=12)}",
            agent=agent,
            round=round_,
            objective="; ".join(output.objectives)[:400],
            retrieval_queries=queries[:4] if agent == "retrieval" else [],
        ).model_dump(mode="json")
        for agent in agents
    ]
    return {**update, "plan": {**output.model_dump(mode="json"), "tasks": tasks}}


def fan_out(state: dict[str, Any]) -> list[Send] | str:
    plan_ = state.get("plan")
    if not plan_ or state.get("budget_exhausted"):
        return "consolidate"
    sends = [
        Send(
            task["agent"],
            {
                "investigation_id": state["investigation_id"],
                "incident_id": state["incident_id"],
                "incident": state["incident"],
                "variant": state["variant"],
                "task": task,
            },
        )
        for task in plan_["tasks"]
    ]
    return sends or "consolidate"


def consolidate(deps: WorkflowDeps, state: dict[str, Any]) -> dict[str, Any]:
    results = state.get("agent_results", [])
    facts = facts_from(results)
    proposed = specialist_hypotheses(results)
    documents = documents_from(results)
    round_ = state.get("round", 1)
    if state.get("budget_exhausted"):
        return {"hypotheses": _drafts_from_findings(proposed), "requested_queries": []}
    request = ModelRequest(
        task=TaskType.INTERPRET_EVIDENCE,
        system=system_prompt("investigation supervisor"),
        prompt=consolidate_prompt(
            state["incident"], facts, proposed, documents, round_, deps.max_rounds
        ),
        context={"facts": facts, "hypotheses": proposed, "documents": documents},
        max_output_tokens=2000,
    )
    try:
        output, result = call_model(
            deps,
            investigation_id=state["investigation_id"],
            agent="supervisor",
            node="consolidate",
            request=request,
            schema=ConsolidationOutput,
        )
    except BudgetExceededError:
        return {
            "hypotheses": _drafts_from_findings(proposed),
            "requested_queries": [],
            "budget_exhausted": True,
        }
    except ModelError as exc:
        if exc.retryable:
            raise
        return {
            "hypotheses": _drafts_from_findings(proposed),
            "requested_queries": [],
            "missing_evidence": [f"consolidation unavailable ({exc.code})"],
        }

    already_asked = {q for r in results for q in r.get("extras", {}).get("queries", [])}
    new_queries = [q for q in output.additional_retrieval_queries if q not in already_asked]
    return {
        "hypotheses": [h.model_dump(mode="json") for h in output.hypotheses],
        "missing_evidence": output.missing_evidence,
        "requested_queries": new_queries if round_ < deps.max_rounds else [],
        "provenance": [
            {
                "step": f"supervisor.consolidate.r{round_}",
                "provider": result.provider,
                "model": result.model,
            }
        ],
    }


def _drafts_from_findings(findings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "code": f["code"],
            "statement": f["statement"],
            "category": f["details"].get("category", "UNKNOWN"),
            "confidence": f["confidence"],
            "supporting_evidence_ids": f["evidence_ids"],
            "contradicting_evidence_ids": f["details"].get("contradicting_evidence_ids", []),
        }
        for f in findings
    ]


def after_consolidate(state: dict[str, Any], *, max_rounds: int, validate: bool) -> str:
    if (
        state.get("requested_queries")
        and state.get("round", 1) < max_rounds
        and not state.get("budget_exhausted")
    ):
        return "plan"
    return "validate" if validate else "report"
