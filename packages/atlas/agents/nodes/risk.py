"""Risk and validation agent.

Two layers, deliberately different in kind:

1. **Deterministic grounding** (always): every hypothesis must cite evidence collected in this
   investigation; facts must cite observations. Fabricated citations are rejected outright.
2. **Model critique** (optional): a different model family challenges the remaining hypotheses
   and may downgrade or reject them. It can only *remove* confidence, never add claims.

A critic is not a guarantee of correctness; the evaluation harness measures whether it helps
(variant ``multi_agent_no_validation`` removes it).
"""

from __future__ import annotations

from typing import Any

from atlas.agents.contracts import ValidationOutput
from atlas.agents.prompts import system_prompt, validate_prompt
from atlas.agents.runtime import WorkflowDeps, call_model
from atlas.agents.state import facts_from
from atlas.application.tracing import TraceEvent, TraceEventType
from atlas.domain.evidence import Confidence, Finding, StatementKind, ground_findings
from atlas.model_gateway.types import BudgetExceededError, ModelError, ModelRequest, TaskType

_DOWNGRADE = {"high": "medium", "medium": "low", "low": "low"}


def hypothesis_findings(
    hypotheses: list[dict[str, Any]], agent: str = "supervisor"
) -> list[Finding]:
    return [
        Finding(
            code=h["code"],
            kind=StatementKind.HYPOTHESIS,
            statement=h["statement"],
            evidence_ids=h["supporting_evidence_ids"],
            confidence=Confidence(h["confidence"]),
            agent=agent,
            details={
                "category": h.get("category", "UNKNOWN"),
                "contradicting_evidence_ids": h.get("contradicting_evidence_ids", []),
            },
        )
        for h in hypotheses
    ]


def ground_hypotheses(
    hypotheses: list[dict[str, Any]], known: set[str], stage: str
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    grounding = ground_findings(hypothesis_findings(hypotheses), known)
    accepted_codes = {f.code for f in grounding.accepted}
    kept = [h for h in hypotheses if h["code"] in accepted_codes]
    rejected = [
        {
            "stage": stage,
            "code": issue.finding_code,
            "agent": issue.agent,
            "problem": issue.problem,
            "statement": next(
                (h["statement"] for h in hypotheses if h["code"] == issue.finding_code), ""
            ),
        }
        for issue in grounding.issues
    ]
    return kept, rejected


def validate(deps: WorkflowDeps, state: dict[str, Any]) -> dict[str, Any]:
    investigation_id = state["investigation_id"]
    known = set(state.get("evidence_ids", []))
    facts = facts_from(state.get("agent_results", []))
    hypotheses, rejected = ground_hypotheses(state.get("hypotheses", []), known, "validation")
    deps.recorder.record(
        TraceEvent(
            investigation_id=investigation_id,
            event_type=TraceEventType.GROUNDING,
            node="validate",
            agent="risk",
            payload={"accepted": [h["code"] for h in hypotheses], "rejected": rejected},
        )
    )
    validation: dict[str, Any] = {"grounding_rejections": len(rejected), "critique": None}
    update: dict[str, Any] = {}

    if hypotheses and not state.get("budget_exhausted"):
        request = ModelRequest(
            task=TaskType.VALIDATE_FINDINGS,
            system=system_prompt("risk and validation reviewer"),
            prompt=validate_prompt(facts, hypotheses),
            context={"facts": facts, "hypotheses": hypotheses},
            max_output_tokens=1200,
        )
        try:
            output, result = call_model(
                deps,
                investigation_id=investigation_id,
                agent="risk",
                node="validate",
                request=request,
                schema=ValidationOutput,
            )
            update["provenance"] = [
                {"step": "risk.validate", "provider": result.provider, "model": result.model}
            ]
            validation["critique"] = output.model_dump(mode="json")
            actions = {c.hypothesis_code: c for c in output.challenges}
            reviewed = []
            for h in hypotheses:
                challenge = actions.get(h["code"])
                if challenge is None or challenge.action == "keep":
                    reviewed.append(h)
                elif challenge.action == "downgrade":
                    reviewed.append(
                        {
                            **h,
                            "confidence": _DOWNGRADE[h["confidence"]],
                            "validation_note": challenge.problem,
                        }
                    )
                else:
                    rejected.append(
                        {
                            "stage": "critique",
                            "code": h["code"],
                            "agent": "risk",
                            "problem": challenge.problem,
                            "statement": h["statement"],
                        }
                    )
            hypotheses = reviewed
        except BudgetExceededError:
            update["budget_exhausted"] = True
            validation["critique_unavailable"] = "budget exhausted"
        except ModelError as exc:
            if exc.retryable:
                raise
            # No same-family fallback by design (see config/model_routing.json).
            validation["critique_unavailable"] = f"{exc.code}: {exc}"[:300]

    update["hypotheses"] = hypotheses
    update["rejected_claims"] = rejected
    update["validation"] = validation
    return update
