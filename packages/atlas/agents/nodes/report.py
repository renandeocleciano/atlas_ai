"""Report agent: assembles the validated ``InvestigationReport``.

Division of labour:

* Facts, timeline, citations, remediation **actions and their parameters** (refund amounts,
  aggregate IDs) are assembled deterministically from analyser output.
* The model writes the executive summary, uncertainties and engineering follow-ups, and those
  follow-ups are grounded like every other claim.
* If the model is unavailable or the budget is gone, a deterministic summary is used and the
  report says so via its provenance.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from atlas.agents.contracts import ReportNarrativeOutput
from atlas.agents.nodes.risk import ground_hypotheses
from atlas.agents.prompts import report_prompt, system_prompt
from atlas.agents.runtime import WorkflowDeps, call_model
from atlas.agents.state import documents_from, facts_from
from atlas.domain.evidence import Evidence, Finding, ground_findings
from atlas.domain.incidents import IncidentCategory, Severity
from atlas.domain.report import (
    ActionType,
    Citation,
    InvestigationReport,
    ProvenanceEntry,
    Recommendation,
    ReportFact,
    ReportHypothesis,
    TimelineEntry,
)
from atlas.model_gateway.types import BudgetExceededError, ModelError, ModelRequest, TaskType
from atlas.shared.clock import utc_now

_ORDER = {"high": 0, "medium": 1, "low": 2}


# Facts computed by deterministic analysers. Only these can parameterise an action; a fact asserted
# by a model (the single-agent baseline) can be reported but never moves money.
ANALYSER_AGENTS = frozenset({"telemetry", "transaction"})


def remediation_actions(facts: list[dict[str, Any]]) -> list[Recommendation]:
    """Deterministic, parameterised actions. Every one requires human approval."""
    actions: list[Recommendation] = []
    for fact in facts:
        if fact.get("agent") not in ANALYSER_AGENTS:
            continue
        d = fact.get("details", {})
        if fact["code"] == "DUPLICATE_CAPTURE":
            actions.append(
                Recommendation(
                    title=f"Refund duplicate capture(s) for order {d['order_id']}",
                    rationale=(
                        f"{d['capture_count']} captures for one order; refund only the later "
                        f"capture(s) ({', '.join(d['duplicate_payment_ids'])})."
                    ),
                    evidence_ids=fact["evidence_ids"],
                    risk="Moves money back to the customer. Wrong target would refund the legitimate charge.",
                    requires_approval=True,
                    action_type=ActionType.SIMULATED_REFUND,
                    parameters={
                        "order_id": d["order_id"],
                        "payment_ids": d["duplicate_payment_ids"],
                        "amount": d["excess_amount"],
                        "currency": d["currency"],
                    },
                )
            )
        elif fact["code"] == "STATE_DIVERGENCE":
            expected = {k: v["expected"] for k, v in d.get("differences", {}).items()}
            actions.append(
                Recommendation(
                    title=f"Rebuild read model for {d['aggregate_id']} from its event stream",
                    rationale="Read-model state differs from the state implied by version order.",
                    evidence_ids=fact["evidence_ids"],
                    risk="Mutates customer-visible subscription state.",
                    requires_approval=True,
                    action_type=ActionType.SIMULATED_STATE_RECONCILIATION,
                    parameters={"aggregate_id": d["aggregate_id"], "expected_state": expected},
                )
            )
        elif fact["code"] == "LEDGER_MISSING_CAPTURE":
            actions.append(
                Recommendation(
                    title=f"Post missing capture journal for order {d['order_id']}",
                    rationale="Provider capture exists without a matching ledger credit.",
                    evidence_ids=fact["evidence_ids"],
                    risk="Ledger mutation; must match provider settlement.",
                    requires_approval=True,
                    action_type=ActionType.SIMULATED_TRANSACTION_REPLAY,
                    parameters={"order_id": d["order_id"]},
                )
            )
    return actions


def ground_facts(
    facts: list[dict[str, Any]], known: set[str]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    grounding = ground_findings([Finding.model_validate(f) for f in facts], known)
    accepted = {(f.code, tuple(f.evidence_ids)) for f in grounding.accepted}
    kept = [f for f in facts if (f["code"], tuple(f["evidence_ids"])) in accepted]
    rejected = [
        {
            "stage": "report",
            "code": f.code,
            "agent": f.agent,
            "problem": issue.problem,
            "statement": f.statement,
        }
        for f, issue in zip(grounding.rejected, grounding.issues, strict=True)
    ]
    return kept, rejected


def _fallback_narrative(
    incident: dict[str, Any], hypotheses: list[dict[str, Any]], partial: bool, reason: str
) -> ReportNarrativeOutput:
    if hypotheses:
        top = hypotheses[0]
        summary = (
            f"{incident['title']}. Leading hypothesis ({top['confidence']} confidence): "
            f"{top['statement']}"
        )
    else:
        summary = f"{incident['title']}. No hypothesis is supported by the collected evidence."
    if partial:
        summary += " The investigation stopped early because its budget was exhausted."
    return ReportNarrativeOutput(
        executive_summary=f"{summary} [Narrative unavailable: {reason}]",
        uncertainties=[f"Narrative generation unavailable: {reason}"],
    )


def _citations(
    deps: WorkflowDeps,
    investigation_id: str,
    facts: list[dict[str, Any]],
    hypotheses: list[dict[str, Any]],
    documents: list[dict[str, Any]],
) -> list[Citation]:
    # Hypothesis support first: those are the citations a reader must be able to check.
    reasons: dict[str, str] = {}
    for h in hypotheses:
        for eid in h["supporting_evidence_ids"]:
            reasons.setdefault(eid, f"Cited in support of hypothesis {h['code']}")
    for fact in facts:
        for eid in fact["evidence_ids"][:2]:
            reasons.setdefault(eid, f"Observed record supporting fact {fact['code']}")
    docs = {d["evidence_id"]: d for d in documents}
    lookup: dict[str, Evidence] = {}
    if deps.evidence_lookup is not None:
        lookup = deps.evidence_lookup(investigation_id, list(reasons))
    citations = []
    for eid, why in list(reasons.items())[:80]:
        if eid in docs:
            d = docs[eid]
            citations.append(
                Citation(
                    evidence_id=eid,
                    source=f"{d['source_path']} (v{d['version']})",
                    excerpt=d["excerpt"][:400],
                    why_relevant=(
                        f"{why}. Retrieved for query '{d['query']}' "
                        f"(matched: {', '.join(d['matched_terms'][:6]) or 'semantic only'})."
                    ),
                )
            )
        else:
            ev = lookup.get(eid)
            citations.append(
                Citation(
                    evidence_id=eid,
                    source=ev.source if ev else eid.split(":", 1)[0],
                    excerpt=(ev.excerpt or ev.summary)[:400] if ev else None,
                    why_relevant=why,
                )
            )
    return citations


def report(deps: WorkflowDeps, state: dict[str, Any]) -> dict[str, Any]:
    investigation_id = state["investigation_id"]
    results = state.get("agent_results", [])
    documents = documents_from(results)
    known = set(state.get("evidence_ids", []))
    # Grounding applies to every variant, including those without the validation agent, and to
    # facts as well as hypotheses: analyser facts always pass; model-asserted facts may not.
    facts, rejected = ground_facts(facts_from(results), known)
    hypotheses, rejected_hypotheses = ground_hypotheses(
        state.get("hypotheses", []), known, "report"
    )
    rejected += rejected_hypotheses
    hypotheses.sort(key=lambda h: _ORDER.get(h["confidence"], 3))
    partial = bool(state.get("budget_exhausted"))
    actions = remediation_actions(facts)
    provenance = list(state.get("provenance", []))

    narrative: ReportNarrativeOutput
    if partial:
        narrative = _fallback_narrative(state["incident"], hypotheses, partial, "budget exhausted")
        provenance.append({"step": "report.narrative", "provider": "atlas", "model": "template"})
    else:
        request = ModelRequest(
            task=TaskType.SYNTHESIZE_REPORT,
            system=system_prompt("report writer"),
            prompt=report_prompt(
                state["incident"],
                facts,
                hypotheses,
                [a.model_dump(mode="json") for a in actions],
                partial,
            ),
            context={
                "incident": state["incident"],
                "facts": facts,
                "hypotheses": hypotheses,
                "actions": [a.model_dump(mode="json") for a in actions],
                "partial": partial,
            },
            max_output_tokens=1800,
        )
        try:
            narrative, result = call_model(
                deps,
                investigation_id=investigation_id,
                agent="report",
                node="report",
                request=request,
                schema=ReportNarrativeOutput,
            )
            provenance.append(
                {"step": "report.narrative", "provider": result.provider, "model": result.model}
            )
        except BudgetExceededError:
            partial = True
            narrative = _fallback_narrative(
                state["incident"], hypotheses, partial, "budget exhausted"
            )
            provenance.append(
                {"step": "report.narrative", "provider": "atlas", "model": "template"}
            )
        except ModelError as exc:
            if exc.retryable:
                raise
            narrative = _fallback_narrative(state["incident"], hypotheses, partial, exc.code)
            provenance.append(
                {"step": "report.narrative", "provider": "atlas", "model": "template"}
            )

    recommendations = list(actions)
    for rec in narrative.recommendations:
        unknown = [e for e in rec.evidence_ids if e not in known]
        if unknown:
            rejected.append(
                {
                    "stage": "report",
                    "code": "RECOMMENDATION",
                    "agent": "report",
                    "problem": "unknown_evidence",
                    "statement": rec.title,
                }
            )
            continue
        recommendations.append(
            Recommendation(
                title=rec.title,
                rationale=rec.rationale,
                evidence_ids=rec.evidence_ids,
                risk=rec.risk,
                requires_approval=False,
            )
        )

    classification = (state.get("classification") or {}).get("classification")
    timeline = [
        TimelineEntry(
            ts=datetime.fromisoformat(t["ts"]),
            description=t["description"],
            evidence_ids=t["evidence_ids"],
            source=t["source"],
        )
        for r in results
        for t in r.get("extras", {}).get("timeline", [])
    ]
    budget = deps.budget.snapshot()
    all_rejected = list(state.get("rejected_claims", [])) + rejected
    confident = [h for h in hypotheses if h["confidence"] in {"high", "medium"}]
    missing = list(state.get("missing_evidence", []))
    for r in results:
        missing += [f"{r['agent']}: {e}" for e in r.get("errors", [])]

    built = InvestigationReport(
        incident_id=state["incident_id"],
        investigation_id=investigation_id,
        generated_at=utc_now(),
        executive_summary=narrative.executive_summary,
        classification=IncidentCategory(classification["category"]) if classification else None,
        classification_source=(state.get("classification") or {}).get("backend"),
        assessed_severity=Severity(classification["severity"]) if classification else None,
        timeline=sorted(timeline, key=lambda t: t.ts),
        confirmed_facts=[
            ReportFact(code=f["code"], statement=f["statement"], evidence_ids=f["evidence_ids"])
            for f in facts
        ],
        hypotheses=[
            ReportHypothesis(
                code=h["code"],
                statement=h["statement"],
                confidence=h["confidence"],
                supporting_evidence_ids=h["supporting_evidence_ids"],
                contradicting_evidence_ids=h.get("contradicting_evidence_ids", []),
                category=IncidentCategory(h.get("category", "UNKNOWN")),
            )
            for h in hypotheses
        ],
        citations=_citations(deps, investigation_id, facts, hypotheses, documents),
        uncertainties=narrative.uncertainties,
        missing_information=missing,
        recommendations=recommendations,
        rejected_claims=all_rejected,
        is_partial=partial,
        insufficient_evidence=not confident,
        provenance=[ProvenanceEntry(**p) for p in provenance],
        total_cost_usd=Decimal(str(budget["cost_usd"])) if not budget["unpriced_calls"] else None,
        total_tokens=int(str(budget["tokens"])),
    )
    return {"report": built.model_dump(mode="json"), "rejected_claims": rejected}
