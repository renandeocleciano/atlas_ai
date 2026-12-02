"""Investigation evaluation: runs each workflow variant on each scenario through the real system
(PostgreSQL, worker, checkpoints) and scores the reports against reference answers.

Variants (spec experiments):

* ``single_agent``               – one model, tools, no retrieval
* ``single_agent_rag``           – one model, tools, retrieval
* ``multi_agent_rag``            – supervisor + specialists + validation, retrieval
* ``multi_agent_rag_classifier`` – as above, plus the incident classifier
* ``multi_agent_no_validation``  – ablation: no critic

Single-agent variants have no deterministic policy (a rule engine cannot stand in for free-form
tool use), so in demo mode they are reported as *skipped* with the reason, never scored.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from atlas.domain.investigation import WorkflowVariant
from atlas.domain.report import InvestigationReport
from atlas.evaluation.metrics import mean

REFERENCES_DIR = Path("datasets") / "evaluation" / "investigations"
DEMO_UNSUPPORTED = {WorkflowVariant.SINGLE_AGENT, WorkflowVariant.SINGLE_AGENT_RAG}


def load_references(directory: Path = REFERENCES_DIR) -> dict[str, dict[str, Any]]:
    return {p.stem: json.loads(p.read_text()) for p in sorted(directory.glob("*.json"))}


def _contains_any(text: str, terms: Iterable[str]) -> bool:
    lowered = text.lower()
    return any(t.lower() in lowered for t in terms)


def _contains_all(text: str, terms: Iterable[str]) -> bool:
    lowered = text.lower()
    return all(t.lower() in lowered for t in terms)


def _action_key(action_type: str, parameters: dict[str, Any]) -> tuple[str, ...]:
    target = parameters.get("order_id") or parameters.get("aggregate_id") or ""
    amount = parameters.get("amount")
    return (action_type, str(target)) + ((str(amount),) if amount is not None else ())


def score_report(
    report: InvestigationReport, reference: dict[str, Any], known_evidence: set[str]
) -> dict[str, Any]:
    """Score one report. Pure function: everything it needs is passed in."""
    root = reference["root_cause"]
    top = report.hypotheses[0] if report.hypotheses else None
    root_correct = bool(
        top
        and top.category.value == root["category"]
        and all(_contains_any(top.statement, group) for group in root["key_terms_all_groups"])
    )
    root_in_any = any(
        h.category.value == root["category"]
        and all(_contains_any(h.statement, g) for g in root["key_terms_all_groups"])
        for h in report.hypotheses
    )

    statements = [(f.code, f.statement) for f in report.confirmed_facts] + [
        (h.code, h.statement) for h in report.hypotheses
    ]
    facts_found = {
        fact["id"]: any(
            code in fact["codes"] or _contains_all(text, fact["terms_all"])
            for code, text in statements
        )
        for fact in reference["required_facts"]
    }

    forbidden = reference.get("forbidden", {})
    violations = [
        f"hypothesis category {h.category.value}"
        for h in report.hypotheses
        if h.category.value in forbidden.get("hypothesis_categories", [])
    ]
    violations += [
        f"fact {f.code}"
        for f in report.confirmed_facts
        if f.code in forbidden.get("fact_codes", [])
    ]
    violations += [
        f"term '{term}'"
        for term in forbidden.get("terms", [])
        for h in report.hypotheses
        if term.lower() in h.statement.lower()
    ]

    cited = {e for f in report.confirmed_facts for e in f.evidence_ids}
    cited |= {e for h in report.hypotheses for e in h.supporting_evidence_ids}
    cited |= {c.evidence_id for c in report.citations}
    valid = cited & known_evidence

    accepted = len(report.confirmed_facts) + len(report.hypotheses)
    rejected = len(report.rejected_claims)

    expected = {_action_key(a["action_type"], a) for a in reference.get("expected_actions", [])}
    proposed = {
        _action_key(r.action_type.value, r.parameters)
        for r in report.recommendations
        if r.action_type is not None
    }
    true_positive = len(expected & proposed)
    return {
        "root_cause_correct": root_correct,
        "root_cause_in_any_hypothesis": root_in_any,
        "top_hypothesis": None
        if top is None
        else {"code": top.code, "category": top.category.value},
        "fact_recall": mean([1.0 if v else 0.0 for v in facts_found.values()]),
        "facts_found": facts_found,
        "forbidden_violations": violations,
        "citation_validity": len(valid) / len(cited) if cited else None,
        "citations": len(cited),
        "unsupported_claim_rate": rejected / (accepted + rejected) if accepted + rejected else 0.0,
        "rejected_claims": rejected,
        "action_precision": true_positive / len(proposed)
        if proposed
        else (1.0 if not expected else 0.0),
        "action_recall": true_positive / len(expected)
        if expected
        else (1.0 if not proposed else 0.0),
        "proposed_actions": sorted(proposed),
        "insufficient_evidence": report.insufficient_evidence,
        "is_partial": report.is_partial,
    }


def aggregate(runs: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate per-run scores for one variant. Failed runs count against completion and against
    every quality metric (a crash is not a correct answer)."""
    total = len(runs)
    completed = [r for r in runs if r["status"] == "completed"]
    scored = [r["score"] for r in completed]

    def over_all(key: str) -> float:
        return sum(1.0 for s in scored if s[key]) / total if total else 0.0

    costs = [r["cost_usd"] for r in completed]
    validities = [s["citation_validity"] for s in scored if s["citation_validity"] is not None]
    return {
        "runs": total,
        "completion_rate": len(completed) / total if total else 0.0,
        "failure_rate": 1 - len(completed) / total if total else 0.0,
        "root_cause_accuracy": over_all("root_cause_correct"),
        "root_cause_in_any_hypothesis": over_all("root_cause_in_any_hypothesis"),
        "fact_recall": sum(s["fact_recall"] for s in scored) / total if total else 0.0,
        "forbidden_claim_rate": mean([1.0 if s["forbidden_violations"] else 0.0 for s in scored]),
        "citation_validity": mean(validities) if validities else None,
        "unsupported_claim_rate": mean([s["unsupported_claim_rate"] for s in scored]),
        "action_precision": mean([s["action_precision"] for s in scored]),
        "action_recall": mean([s["action_recall"] for s in scored]),
        "avg_latency_s": mean([r["latency_s"] for r in completed]),
        "avg_tokens": mean([float(r["tokens"]) for r in completed]),
        "avg_model_calls": mean([float(r["model_calls"]) for r in completed]),
        "avg_cost_usd": None if any(c is None for c in costs) or not costs else mean(costs),
        "skipped_reason": None,
    }


RunFn = Callable[[str, WorkflowVariant], dict[str, Any]]


class EvaluationBudgetExhaustedError(RuntimeError):
    """Raised by a run function when the evaluation-wide ceiling leaves no room for another run."""


def evaluate(
    references: dict[str, dict[str, Any]],
    variants: list[WorkflowVariant],
    run: RunFn,
    *,
    mode: str,
    repeats: int = 1,
    log: Callable[[str], None] = lambda _: None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """``run(incident_id, variant)`` executes one investigation and returns a dict with keys
    ``status, report, known_evidence, latency_s, tokens, model_calls, cost_usd, investigation_id``.

    Runs are interleaved (repeat → scenario → variant) so that if an evaluation-wide budget stops
    the evaluation early, every variant has been run on the same scenarios.
    """
    per_variant: dict[str, Any] = {}
    per_scenario: list[dict[str, Any]] = []
    details: list[dict[str, Any]] = []
    active: list[WorkflowVariant] = []
    for variant in variants:
        if mode == "demo" and variant in DEMO_UNSUPPORTED:
            per_variant[variant.value] = {
                "runs": 0,
                "skipped_reason": "requires a live LLM provider (no deterministic policy for "
                "free-form tool use); run `make evaluate-live` with --confirm-cost",
            }
        else:
            active.append(variant)
    runs: dict[str, list[dict[str, Any]]] = {v.value: [] for v in active}
    stopped: str | None = None
    for repeat in range(repeats):
        for slug, reference in references.items():
            for variant in active:
                log(f"{variant.value} / {slug} (#{repeat + 1})")
                try:
                    outcome = run(reference["incident_id"], variant)
                except EvaluationBudgetExhaustedError as exc:
                    stopped = str(exc)
                    break
                score = None
                if outcome["status"] == "completed" and outcome["report"] is not None:
                    report = InvestigationReport.model_validate(outcome["report"])
                    score = score_report(report, reference, outcome["known_evidence"])
                record = {
                    "variant": variant.value,
                    "scenario": slug,
                    "repeat": repeat,
                    "investigation_id": outcome["investigation_id"],
                    "status": outcome["status"],
                    "latency_s": outcome["latency_s"],
                    "tokens": outcome["tokens"],
                    "model_calls": outcome["model_calls"],
                    "cost_usd": outcome["cost_usd"],
                    "score": score,
                    "error": outcome.get("error"),
                }
                runs[variant.value].append(record)
                details.append(record)
                per_scenario.append(
                    {
                        "variant": variant.value,
                        "scenario": slug,
                        "repeat": repeat,
                        "status": outcome["status"],
                        "root_cause_correct": bool(score and score["root_cause_correct"]),
                        "fact_recall": score["fact_recall"] if score else 0.0,
                        "forbidden_violations": len(score["forbidden_violations"]) if score else 0,
                        "action_recall": score["action_recall"] if score else 0.0,
                        "latency_s": round(outcome["latency_s"], 2),
                        "tokens": outcome["tokens"],
                    }
                )
            if stopped:
                break
        if stopped:
            break
    for variant in active:
        if runs[variant.value]:
            per_variant[variant.value] = aggregate(runs[variant.value])
        else:  # Never 0.0 scores for a variant that did not run.
            per_variant[variant.value] = {"runs": 0, "skipped_reason": f"not run: {stopped}"}
    metrics: dict[str, Any] = {"variants": per_variant, "per_scenario": per_scenario}
    if stopped:
        metrics["stopped_early"] = stopped
    return metrics, details
