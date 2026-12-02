"""Classifier evaluation on the held-out *test* split (families never seen in training).

Reports, per backend: accuracy, macro precision/recall/F1, per-class F1, confusion matrix,
severity accuracy, abstention (``needs_more_evidence``) accuracy, accuracy per difficulty kind,
valid-output rate, latency (mean/p95), tokens and cost per classification.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from atlas.domain.classification import IncidentClassification
from atlas.domain.incidents import IncidentCategory
from atlas.evaluation.metrics import classification_report, mean, percentile
from atlas.fine_tuning.dataset import Example


@dataclass
class Outcome:
    classification: IncidentClassification | None
    latency_ms: float
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float | None = 0.0
    error: str | None = None


Predictor = Callable[[str], Outcome]


def evaluate_backend(
    name: str,
    predict: Predictor,
    test: list[Example],
    *,
    log: Callable[[str], None] = lambda _: None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    labels = [c.value for c in IncidentCategory]
    outcomes: list[Outcome] = []
    for i, example in enumerate(test, start=1):
        outcomes.append(predict(example.text))
        if i % 25 == 0:
            log(f"{name}: {i}/{len(test)}")
    predicted = [o.classification.category.value if o.classification else None for o in outcomes]
    gold = [e.label.category.value for e in test]
    report = classification_report(gold, predicted, labels)

    def acc(pairs: list[tuple[Example, Outcome]], attr: str) -> float:
        return mean(
            [
                1.0
                if o.classification and getattr(o.classification, attr) == getattr(e.label, attr)
                else 0.0
                for e, o in pairs
            ]
        )

    pairs = list(zip(test, outcomes, strict=True))
    by_kind = {}
    for kind in sorted({e.provenance["kind"] for e in test}):
        subset = [(e, o) for e, o in pairs if e.provenance["kind"] == kind]
        by_kind[kind] = {"n": len(subset), "accuracy": acc(subset, "category")}
    costs = [o.cost_usd for o in outcomes]
    latencies = [o.latency_ms for o in outcomes]
    metrics = {
        **report,
        "severity_accuracy": acc(pairs, "severity"),
        "needs_more_evidence_accuracy": acc(pairs, "needs_more_evidence"),
        "accuracy_by_kind": by_kind,
        "avg_latency_ms": mean(latencies),
        "p95_latency_ms": percentile(latencies, 95),
        "avg_input_tokens": mean([float(o.input_tokens) for o in outcomes]),
        "avg_output_tokens": mean([float(o.output_tokens) for o in outcomes]),
        "avg_tokens": mean([float(o.input_tokens + o.output_tokens) for o in outcomes]),
        "cost_per_classification_usd": None
        if any(c is None for c in costs)
        else mean([float(c) for c in costs if c is not None]),
        "errors": sorted({o.error for o in outcomes if o.error}),
        "skipped_reason": None,
    }
    details = [
        {
            "backend": name,
            "example_id": e.id,
            "kind": e.provenance["kind"],
            "gold": e.label.category.value,
            "predicted": p,
            "latency_ms": round(o.latency_ms, 1),
            "error": o.error,
        }
        for e, o, p in zip(test, outcomes, predicted, strict=True)
    ]
    return metrics, details


def timed(fn: Callable[[str], IncidentClassification]) -> Predictor:
    """Wrap a local, free predictor (e.g. TF-IDF)."""

    def run(text: str) -> Outcome:
        started = time.perf_counter()
        try:
            result = fn(text)
        except Exception as exc:
            return Outcome(None, (time.perf_counter() - started) * 1000, error=type(exc).__name__)
        return Outcome(result, (time.perf_counter() - started) * 1000)

    return run
