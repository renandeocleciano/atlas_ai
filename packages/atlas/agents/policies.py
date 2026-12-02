"""Deterministic demo policies: what the ``deterministic`` provider answers in demo mode.

These are rules over the *structured* context of a request (finding codes, evidence IDs,
inventories). They never read prose, never see evaluation references, and are general: the same
rule fires for any incident whose records show the same pattern, which is why they behave
sensibly on the control scenario where timeouts occur without duplicates.

They exist so reviewers can run the product without API keys and so CI can test orchestration
deterministically. Results produced with them are labelled ``deterministic`` and must not be read
as evidence of LLM reasoning quality.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel

from atlas.agents.contracts import (
    Challenge,
    ConsolidationOutput,
    HypothesisDraft,
    InterpretationOutput,
    InvestigationPlanOutput,
    NarrativeRecommendation,
    ReportNarrativeOutput,
    ValidationOutput,
)
from atlas.domain.classification import IncidentClassification
from atlas.domain.evidence import Confidence
from atlas.domain.incidents import IncidentCategory, Severity
from atlas.model_gateway.providers.local import Policy, tokenize
from atlas.model_gateway.types import ModelRequest, TaskType


@dataclass(frozen=True)
class HypothesisRule:
    code: str
    category: IncidentCategory
    statement: str
    # The rule fires when every group has at least one present code.
    required: tuple[frozenset[str], ...]
    supporting: tuple[str, ...]
    excluded: frozenset[str] = frozenset()
    doc_terms: tuple[str, ...] = ()
    missing_if_absent: tuple[tuple[str, str], ...] = ()  # (code, description)


RULES: tuple[HypothesisRule, ...] = (
    HypothesisRule(
        code="RETRY_WITHOUT_IDEMPOTENCY_KEY",
        category=IncidentCategory.DUPLICATE_CAPTURE,
        statement=(
            "Retries issued after provider timeouts carried new idempotency keys, so the provider "
            "processed them as new charges while the original timed-out charges had also been "
            "captured, producing duplicate captures."
        ),
        required=(
            frozenset(
                {
                    "IDEMPOTENCY_KEY_NOT_REUSED_ON_RETRY",
                    "RETRY_AFTER_TIMEOUT_WITH_NEW_IDEMPOTENCY_KEY",
                }
            ),
            frozenset({"DUPLICATE_CAPTURE"}),
        ),
        supporting=(
            "DUPLICATE_CAPTURE",
            "IDEMPOTENCY_KEY_NOT_REUSED_ON_RETRY",
            "RETRY_AFTER_TIMEOUT_WITH_NEW_IDEMPOTENCY_KEY",
            "CAPTURED_AFTER_TIMEOUT",
            "LEDGER_OVERCHARGE",
            "TIMEOUT_OBSERVED",
        ),
        doc_terms=("idempotency", "retry", "timeout"),
        missing_if_absent=(("LEDGER_OVERCHARGE", "ledger confirmation of the duplicate amount"),),
    ),
    HypothesisRule(
        code="RETRY_WITH_NEW_IDEMPOTENCY_KEY",
        category=IncidentCategory.DUPLICATE_CAPTURE,
        statement=(
            "Requests were retried after timeouts with a different idempotency key, which allows "
            "the provider to charge twice; payment records are needed to confirm duplicates."
        ),
        required=(frozenset({"RETRY_AFTER_TIMEOUT_WITH_NEW_IDEMPOTENCY_KEY"}),),
        excluded=frozenset({"DUPLICATE_CAPTURE", "IDEMPOTENCY_KEY_NOT_REUSED_ON_RETRY"}),
        supporting=("RETRY_AFTER_TIMEOUT_WITH_NEW_IDEMPOTENCY_KEY", "TIMEOUT_OBSERVED"),
        doc_terms=("idempotency", "retry"),
        missing_if_absent=(("DUPLICATE_CAPTURE", "payment attempts grouped by order"),),
    ),
    HypothesisRule(
        code="PROVIDER_LATENCY_TIMEOUTS",
        category=IncidentCategory.EXTERNAL_PROVIDER_FAILURE,
        statement=(
            "The external provider became slow enough to exceed the client timeout; retries were "
            "deduplicated by idempotency key and no duplicate capture is visible in the records."
        ),
        required=(
            frozenset({"TIMEOUT_OBSERVED", "SPAN_TIMEOUT"}),
            frozenset({"IDEMPOTENT_RETRY_OK", "RETRY_AFTER_TIMEOUT"}),
        ),
        excluded=frozenset({"DUPLICATE_CAPTURE", "LOCK_WAIT", "LOCK_CONTENTION"}),
        supporting=(
            "TIMEOUT_OBSERVED",
            "SPAN_TIMEOUT",
            "IDEMPOTENT_RETRY_OK",
            "RETRY_AFTER_TIMEOUT",
            "LATENCY_SPIKE",
            "CAPTURED_AFTER_TIMEOUT",
        ),
        doc_terms=("timeout", "provider", "latency"),
    ),
    HypothesisRule(
        code="OUT_OF_ORDER_EVENT_APPLICATION",
        category=IncidentCategory.EVENT_ORDERING_FAILURE,
        statement=(
            "The consumer applied a later aggregate version before an earlier one; when the earlier "
            "event was applied afterwards it overwrote newer state, leaving the read model "
            "inconsistent with the event stream."
        ),
        required=(frozenset({"OUT_OF_ORDER_PROCESSING"}),),
        supporting=(
            "OUT_OF_ORDER_PROCESSING",
            "STATE_DIVERGENCE",
            "EVENT_TIMESTAMP_DISAGREES_WITH_VERSION",
            "EVENT_VERSION_GAP",
        ),
        doc_terms=("version", "order", "gap"),
        missing_if_absent=(("STATE_DIVERGENCE", "read-model snapshot compared with event stream"),),
    ),
    HypothesisRule(
        code="HOT_ROW_LOCK_CONTENTION",
        category=IncidentCategory.DATABASE_CONTENTION,
        statement=(
            "Concurrent transactions contended for the same row locks; lock waits held pool "
            "connections until the pool saturated, causing timeouts and 503s."
        ),
        required=(frozenset({"LOCK_WAIT", "LOCK_CONTENTION", "DB_LOCK_ERRORS"}),),
        supporting=(
            "LOCK_WAIT",
            "LOCK_CONTENTION",
            "DB_LOCK_ERRORS",
            "CONNECTION_POOL_SATURATED",
            "LATENCY_SPIKE",
            "RETRY_STORM",
        ),
        doc_terms=("lock", "contention", "row"),
    ),
    HypothesisRule(
        code="RETRY_AMPLIFICATION",
        category=IncidentCategory.RETRY_STORM,
        statement=(
            "Immediate retries multiplied load on an already-degraded dependency, amplifying the "
            "incident (contributing factor)."
        ),
        required=(frozenset({"RETRY_STORM"}),),
        supporting=("RETRY_STORM", "DB_LOCK_ERRORS", "TIMEOUT_OBSERVED"),
        doc_terms=("retry", "backoff"),
    ),
    HypothesisRule(
        code="LEDGER_DOUBLE_POSTING",
        category=IncidentCategory.LEDGER_MISMATCH,
        statement="The ledger records more money collected for some orders than the order amount.",
        required=(frozenset({"LEDGER_OVERCHARGE", "LEDGER_UNBALANCED_JOURNAL"}),),
        excluded=frozenset({"DUPLICATE_CAPTURE"}),
        supporting=("LEDGER_OVERCHARGE", "LEDGER_UNBALANCED_JOURNAL"),
        doc_terms=("ledger",),
    ),
)


def _by_code(facts: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    grouped: dict[str, list[dict[str, Any]]] = {}
    for fact in facts:
        grouped.setdefault(fact["code"], []).append(fact)
    return grouped


def _doc_support(rule: HypothesisRule, documents: list[dict[str, Any]]) -> list[str]:
    ids = []
    for doc in documents:
        if doc.get("flagged_instructions"):
            continue  # Never let flagged content support a hypothesis.
        text = set(
            tokenize(f"{doc.get('title', '')} {doc.get('section') or ''} {doc.get('excerpt', '')}")
        )
        if sum(term in text for term in rule.doc_terms) >= min(2, len(rule.doc_terms)):
            ids.append(doc["evidence_id"])
    return ids[:3]


def apply_rules(
    facts: list[dict[str, Any]], documents: list[dict[str, Any]] | None = None
) -> tuple[list[HypothesisDraft], list[str], list[str]]:
    """Return (hypotheses, missing evidence, retrieval queries for uncovered hypotheses)."""
    grouped = _by_code(facts)
    present = set(grouped)
    hypotheses: list[HypothesisDraft] = []
    missing: list[str] = []
    queries: list[str] = []
    for rule in RULES:
        if present & rule.excluded or not all(present & group for group in rule.required):
            continue
        supporting_facts = [f for code in rule.supporting for f in grouped.get(code, [])]
        evidence: list[str] = []
        for fact in supporting_facts:
            for eid in fact["evidence_ids"][:4]:
                if eid not in evidence:
                    evidence.append(eid)
        agents = {f["agent"] for f in supporting_facts}
        matched_groups = sum(1 for code in rule.supporting if code in present)
        confidence = (
            Confidence.HIGH
            if len(agents) >= 2 and matched_groups >= 3
            else Confidence.MEDIUM
            if matched_groups >= 2
            else Confidence.LOW
        )
        doc_ids = _doc_support(rule, documents or [])
        if rule.doc_terms and not doc_ids and documents is not None:
            queries.append(" ".join(rule.doc_terms) + " " + rule.code.lower().replace("_", " "))
        for code, description in rule.missing_if_absent:
            if code not in present:
                missing.append(description)
        hypotheses.append(
            HypothesisDraft(
                code=rule.code,
                statement=rule.statement,
                category=rule.category,
                confidence=confidence,
                supporting_evidence_ids=(evidence[:17] + doc_ids)[:20],
            )
        )
    order = {Confidence.HIGH: 0, Confidence.MEDIUM: 1, Confidence.LOW: 2}
    hypotheses.sort(key=lambda h: (order[h.confidence], RULES.index(_rule(h.code))))
    return hypotheses, missing, queries[:3]


def _rule(code: str) -> HypothesisRule:
    return next(r for r in RULES if r.code == code)


# ------------------------------------------------------------------------------ the policies
def _plan(req: ModelRequest) -> BaseModel:
    ctx = req.context
    inventory: dict[str, int] = ctx["inventory"]
    agents: list[Any] = []
    if any(inventory.get(k, 0) for k in ("logs", "spans", "metrics")):
        agents.append("telemetry")
    if any(
        inventory.get(k, 0)
        for k in ("payment_attempts", "ledger_entries", "domain_events", "state_snapshots")
    ):
        agents.append("transaction")
    agents.append("retrieval")
    if ctx["round"] > 1:
        agents = ["retrieval"]
    queries = ctx.get("requested_queries") or [ctx["incident"]["title"]]
    return InvestigationPlanOutput(
        objectives=[f"Establish what the {a} sources show" for a in agents],
        agents=agents,
        retrieval_queries=queries[:4],
        rationale=f"Rule-based plan: run specialists whose sources have records ({inventory}).",
    )


def _interpret(req: ModelRequest) -> BaseModel:
    if req.response_schema is ConsolidationOutput:
        hypotheses, missing, queries = apply_rules(req.context["facts"], req.context["documents"])
        return ConsolidationOutput(
            hypotheses=hypotheses,
            missing_evidence=missing,
            additional_retrieval_queries=queries,
        )
    hypotheses, missing, _ = apply_rules(req.context["facts"])
    return InterpretationOutput(hypotheses=hypotheses, open_questions=missing)


def _validate(req: ModelRequest) -> BaseModel:
    facts_by_evidence: dict[str, str] = {}
    for fact in req.context["facts"]:
        for eid in fact["evidence_ids"]:
            facts_by_evidence.setdefault(eid, fact["agent"])
    challenges = []
    for h in req.context["hypotheses"]:
        ids = h["supporting_evidence_ids"]
        observational = [i for i in ids if not i.startswith("doc:")]
        agents = {facts_by_evidence[i] for i in observational if i in facts_by_evidence}
        if not observational:
            challenges.append(
                Challenge(
                    hypothesis_code=h["code"],
                    action="reject",
                    problem="Supported only by documentation.",
                )
            )
        elif h["confidence"] == "high" and len(agents) < 2:
            challenges.append(
                Challenge(
                    hypothesis_code=h["code"],
                    action="downgrade",
                    problem="High confidence but only one independent source.",
                )
            )
        else:
            challenges.append(
                Challenge(
                    hypothesis_code=h["code"],
                    action="keep",
                    problem=f"Supported by {len(agents)} source(s).",
                )
            )
    return ValidationOutput(
        challenges=challenges, assessment="Rule-based validation: corroboration and evidence type."
    )


def _report(req: ModelRequest) -> BaseModel:
    ctx = req.context
    hyps = ctx["hypotheses"]
    incident = ctx["incident"]
    if hyps:
        top = hyps[0]
        summary = (
            f"{incident['title']}. Most likely cause ({top['confidence']} confidence): "
            f"{top['statement']} {len(ctx['facts'])} deterministic finding(s) support the analysis."
        )
    else:
        summary = (
            f"{incident['title']}. The available records do not support a root-cause hypothesis; "
            "the investigation found insufficient evidence."
        )
    if ctx["partial"]:
        summary += " The investigation stopped early because its budget was exhausted."
    uncertainties = [
        f"{h['code']} is rated {h['confidence']} confidence."
        for h in hyps
        if h["confidence"] != "high"
    ]
    recs = [
        NarrativeRecommendation(
            title=f"Address {h['code'].lower().replace('_', ' ')}",
            rationale=h["statement"],
            evidence_ids=h["supporting_evidence_ids"][:5],
            risk="Code or configuration change; validate in staging first.",
        )
        for h in hyps[:3]
    ]
    return ReportNarrativeOutput(
        executive_summary=summary[:1800], uncertainties=uncertainties, recommendations=recs
    )


_CLASS_KEYWORDS: dict[IncidentCategory, tuple[str, ...]] = {
    IncidentCategory.DUPLICATE_CAPTURE: (
        "charged twice",
        "two card charges",
        "duplicate",
        "double",
    ),
    IncidentCategory.EVENT_ORDERING_FAILURE: (
        "rebalance",
        "out of order",
        "still shows",
        "cancelled",
    ),
    IncidentCategory.DATABASE_CONTENTION: ("database", "lock", "flash sale", "503"),
    IncidentCategory.EXTERNAL_PROVIDER_FAILURE: ("provider", "acmepay", "timed out"),
}


def _classify(req: ModelRequest) -> BaseModel:
    text = req.context["incident"]["description"].lower()
    scores = {c: sum(k in text for k in kws) for c, kws in _CLASS_KEYWORDS.items()}
    best = max(scores, key=lambda c: scores[c])
    category = best if scores[best] > 0 else IncidentCategory.UNKNOWN
    return IncidentClassification(
        category=category,
        severity=Severity(req.context["incident"]["reported_severity"]),
        suspected_subsystem=req.context["incident"]["service"],
        explanation="Keyword rules over the incident description (demo policy).",
        uncertainty_indicators=["keyword heuristic"],
        needs_more_evidence=True,
    )


DEMO_POLICIES: dict[TaskType, Policy] = {
    TaskType.PLAN_INVESTIGATION: _plan,
    TaskType.INTERPRET_EVIDENCE: _interpret,
    TaskType.VALIDATE_FINDINGS: _validate,
    TaskType.SYNTHESIZE_REPORT: _report,
    TaskType.CLASSIFY_INCIDENT: _classify,
    # SINGLE_AGENT_INVESTIGATION deliberately has no demo policy: the single-agent baseline is
    # defined by an LLM reasoning over raw tool output, which rules cannot stand in for.
}
