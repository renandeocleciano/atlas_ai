"""Single-agent baseline: one model with every read-only tool and a bounded tool-calling loop.

This is the design a reviewer will ask about ("why not one LLM with tools?"), implemented
honestly so the two architectures can be compared on the same scenarios. It has no deterministic
analysers: the model sees raw tool output and must find the facts itself. Its claims go through
the same grounding check in the report node.

Tool calling is done through structured output (a ``SingleAgentStep`` JSON object) rather than a
provider's native tool-call API, so OpenAI and Gemini are driven identically and every argument is
validated by the same Pydantic models the tools use.
"""

from __future__ import annotations

import json
import time
from typing import Any

from atlas.agents.contracts import AgentResult, ExecutionMetadata, SingleAgentStep
from atlas.agents.prompts import single_agent_prompt, system_prompt
from atlas.agents.runtime import CallStats, WorkflowDeps, call_model
from atlas.application.tools import ToolArgumentError, ToolPermissionError, invoke_tool, tools_for
from atlas.domain.evidence import Confidence, Finding, StatementKind
from atlas.domain.investigation import WorkflowVariant
from atlas.model_gateway.types import BudgetExceededError, ModelRequest, TaskType

MAX_STEPS = 6
MAX_RESULT_CHARS = 6000


def single_agent(deps: WorkflowDeps, state: dict[str, Any]) -> dict[str, Any]:
    started = time.perf_counter()
    investigation_id = state["investigation_id"]
    use_rag = WorkflowVariant(state["variant"]) is WorkflowVariant.SINGLE_AGENT_RAG
    agent_name = "single_agent" if use_rag else "single_agent_no_rag"
    ctx = deps.tool_context(investigation_id, state["incident_id"])
    tools = [t.schema() for t in tools_for(agent_name)]
    history: list[str] = []
    evidence_ids: list[str] = []
    stats = CallStats()
    errors: list[str] = []
    provenance: list[dict[str, str]] = []
    final = None
    facts: list[Finding] = []
    exhausted = False

    for step in range(1, MAX_STEPS + 1):
        request = ModelRequest(
            task=TaskType.SINGLE_AGENT_INVESTIGATION,
            system=system_prompt("incident investigator"),
            prompt=single_agent_prompt(state["incident"], tools, history, step, MAX_STEPS),
            context={"step": step},
            max_output_tokens=3000,
        )
        try:
            output, result = call_model(
                deps,
                investigation_id=investigation_id,
                agent="single_agent",
                node="single_agent",
                request=request,
                schema=SingleAgentStep,
                stats=stats,
            )
        except BudgetExceededError as exc:
            errors.append(f"budget: {exc}")
            exhausted = True
            break
        provenance = [{"step": "single_agent", "provider": result.provider, "model": result.model}]
        if output.final is not None or step == MAX_STEPS:
            final = output.final
            facts = [
                Finding(
                    code=f.code,
                    kind=StatementKind.FACT,
                    statement=f.statement,
                    evidence_ids=f.supporting_evidence_ids,
                    # Model-asserted, not computed: grounded in the report, never used for actions.
                    confidence=Confidence.MEDIUM,
                    agent="single_agent",
                    details={"source": "model_asserted"},
                )
                for f in output.facts
            ]
            break
        history.append(f"Step {step} thought: {output.thought}")
        for call in output.tool_calls:
            try:
                tool_result = invoke_tool(ctx, agent_name, call.tool, call.arguments)
            except (ToolPermissionError, ToolArgumentError) as exc:
                history.append(f"Tool {call.tool} rejected: {exc}"[:500])
                continue
            evidence_ids += [e.id for e in tool_result.evidence]
            rendered = json.dumps(tool_result.records, default=str)
            if len(rendered) > MAX_RESULT_CHARS:
                rendered = rendered[:MAX_RESULT_CHARS] + " …(truncated; narrow your filters)"
            history.append(f"Tool {call.tool}({json.dumps(call.arguments)}) -> {rendered}")

    hypotheses = [h.model_dump(mode="json") for h in (final.hypotheses if final else [])]
    result_model = AgentResult(
        agent="single_agent",
        task_id=f"single_{investigation_id}",
        round=1,
        findings=facts,
        evidence_ids=sorted(set(evidence_ids)),
        errors=errors,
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
        "agent_results": [result_model.model_dump(mode="json")],
        "evidence_ids": sorted(set(evidence_ids)),
        "hypotheses": hypotheses,
        "missing_evidence": final.missing_evidence
        if final
        else ["single agent gave no final answer"],
        "provenance": provenance,
    }
    if exhausted:
        update["budget_exhausted"] = True
    return update
