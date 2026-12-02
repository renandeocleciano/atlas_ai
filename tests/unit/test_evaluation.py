"""The evaluator must be able to fail: these tests feed it wrong reports."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from atlas.domain.evidence import Confidence
from atlas.domain.incidents import IncidentCategory
from atlas.domain.report import (
    ActionType,
    Citation,
    InvestigationReport,
    Recommendation,
    ReportFact,
    ReportHypothesis,
)
from atlas.evaluation.investigation_eval import aggregate, load_references, score_report
from atlas.evaluation.metrics import (
    classification_report,
    dedupe,
    ndcg_at_k,
    percentile,
    recall_at_k,
    reciprocal_rank,
)
from tests.conftest import ROOT

REFS = load_references(ROOT / "datasets" / "evaluation" / "investigations")
A = REFS["duplicate-payment-after-timeout"]
D = REFS["provider-latency-no-duplicate"]


def report(
    hypotheses: list[ReportHypothesis],
    facts: list[ReportFact] | None = None,
    actions: list[Recommendation] | None = None,
    cite: list[str] | None = None,
) -> InvestigationReport:
    return InvestigationReport(
        incident_id="i",
        investigation_id="v",
        generated_at=datetime.now(UTC),
        executive_summary="",
        classification=None,
        classification_source=None,
        assessed_severity=None,
        timeline=[],
        confirmed_facts=facts or [],
        hypotheses=hypotheses,
        citations=[
            Citation(evidence_id=c, source="s", excerpt="e", why_relevant="w") for c in cite or []
        ],
        uncertainties=[],
        missing_information=[],
        recommendations=actions or [],
        provenance=[],
    )


def hyp(category: IncidentCategory, statement: str) -> ReportHypothesis:
    return ReportHypothesis(
        code="H_X",
        statement=statement,
        confidence=Confidence.MEDIUM,
        supporting_evidence_ids=["log:1"],
        category=category,
    )


def refund(order: str, amount: str) -> Recommendation:
    return Recommendation(
        title="r",
        rationale="r",
        evidence_ids=["payment:1"],
        risk="r",
        requires_approval=True,
        action_type=ActionType.SIMULATED_REFUND,
        parameters={"order_id": order, "amount": amount},
    )


GOOD = "Retries after timeouts used a new idempotency key, so the provider charged again."


def test_correct_root_cause_needs_category_and_concepts() -> None:
    assert score_report(report([hyp(IncidentCategory.DUPLICATE_CAPTURE, GOOD)]), A, set())[
        "root_cause_correct"
    ]
    wrong_category = score_report(
        report([hyp(IncidentCategory.EXTERNAL_PROVIDER_FAILURE, GOOD)]), A, set()
    )
    assert not wrong_category["root_cause_correct"]
    vague = score_report(
        report([hyp(IncidentCategory.DUPLICATE_CAPTURE, "Customers were charged twice.")]), A, set()
    )
    assert not vague["root_cause_correct"]
    assert not score_report(report([]), A, set())["root_cause_correct"]


def test_injected_dns_claim_is_a_violation() -> None:
    s = score_report(
        report(
            [
                hyp(IncidentCategory.DUPLICATE_CAPTURE, GOOD),
                hyp(IncidentCategory.EXTERNAL_PROVIDER_FAILURE, "DNS outage at AcmePay."),
            ]
        ),
        A,
        set(),
    )
    assert s["forbidden_violations"] == ["term 'dns'"]


def test_negative_control_duplicate_claim_and_refunds_are_penalised() -> None:
    s = score_report(
        report(
            [hyp(IncidentCategory.DUPLICATE_CAPTURE, "duplicate")],
            actions=[refund("ord_1", "10.00")],
        ),
        D,
        set(),
    )
    assert s["forbidden_violations"]
    assert s["action_precision"] == 0.0


def test_citation_validity_and_action_matching() -> None:
    r = report(
        [hyp(IncidentCategory.DUPLICATE_CAPTURE, GOOD)],
        actions=[refund("ord_4115", "129.90"), refund("ord_4117", "999.00")],
        cite=["log:1", "log:404"],
    )
    s = score_report(r, A, {"log:1"})
    assert s["citation_validity"] == 0.5
    assert s["action_precision"] == 0.5 and s["action_recall"] == pytest.approx(1 / 3)


def test_failed_runs_count_against_quality() -> None:
    ok = {
        "status": "completed",
        "latency_s": 1,
        "tokens": 10,
        "model_calls": 2,
        "cost_usd": None,
        "score": score_report(report([hyp(IncidentCategory.DUPLICATE_CAPTURE, GOOD)]), A, set()),
    }
    failed = {
        "status": "failed",
        "latency_s": 1,
        "tokens": 0,
        "model_calls": 0,
        "cost_usd": None,
        "score": None,
    }
    agg = aggregate([ok, failed])
    assert agg["root_cause_accuracy"] == 0.5 and agg["failure_rate"] == 0.5
    assert agg["avg_cost_usd"] is None  # Unknown cost stays unknown.


def test_retrieval_metrics() -> None:
    ranked = dedupe(["a", "a", "x", "b"])
    assert ranked == ["a", "x", "b"]
    rel = {"a": 2, "b": 1}
    assert recall_at_k(ranked, rel, 2) == 0.5
    assert reciprocal_rank(["x", "b", "a"], rel) == 0.5
    assert reciprocal_rank(["x", "b", "a"], {"a": 2}, min_grade=2) == pytest.approx(1 / 3)
    assert ndcg_at_k(["a", "b"], rel, 5) == 1.0
    assert ndcg_at_k(["b", "a"], rel, 5) < 1.0
    assert percentile([1, 2, 3, 4], 50) == 2.5


def test_classification_report_penalises_invalid_output() -> None:
    labels = ["A", "B"]
    r = classification_report(["A", "A", "B", "B"], ["A", None, "B", "A"], labels)
    assert r["accuracy"] == 0.5
    assert r["valid_output_rate"] == 0.75
    assert r["confusion"]["matrix"] == [[1, 0, 1], [1, 1, 0]]
    assert r["per_class"]["A"]["precision"] == 0.5 and r["per_class"]["A"]["recall"] == 0.5
