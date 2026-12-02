"""Metric functions shared by the evaluations. Pure, deterministic and unit tested.

Retrieval metrics are computed over *documents*, not chunks: a ranked chunk list is collapsed to the
order in which documents first appear. Relevance is graded (2 = primary answer, 1 = supporting).
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any


def dedupe(ranked: Sequence[str]) -> list[str]:
    seen: set[str] = set()
    out = []
    for item in ranked:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


def recall_at_k(ranked: Sequence[str], relevant: Mapping[str, int], k: int) -> float:
    """Share of relevant items (grade >= 1) found in the top ``k``."""
    wanted = {doc for doc, grade in relevant.items() if grade > 0}
    if not wanted:
        return 0.0
    return len(wanted & set(ranked[:k])) / len(wanted)


def reciprocal_rank(
    ranked: Sequence[str], relevant: Mapping[str, int], min_grade: int = 1
) -> float:
    for position, item in enumerate(ranked, start=1):
        if relevant.get(item, 0) >= min_grade:
            return 1.0 / position
    return 0.0


def ndcg_at_k(ranked: Sequence[str], relevant: Mapping[str, int], k: int) -> float:
    """Normalised discounted cumulative gain with graded gains ``2^grade - 1``."""

    def dcg(grades: Sequence[int]) -> float:
        return float(sum((2.0**g - 1) / math.log2(i + 2) for i, g in enumerate(grades[:k])))

    ideal = dcg(sorted(relevant.values(), reverse=True))
    if ideal == 0:
        return 0.0
    return dcg([relevant.get(item, 0) for item in ranked]) / ideal


def percentile(values: Sequence[float], q: float) -> float:
    """Linear-interpolation percentile (``q`` in [0, 100]). Empty input gives 0."""
    if not values:
        return 0.0
    ordered = sorted(values)
    position = (len(ordered) - 1) * q / 100
    low, high = math.floor(position), math.ceil(position)
    if low == high:
        return ordered[low]
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def mean(values: Sequence[float]) -> float:
    return sum(values) / len(values) if values else 0.0


# ------------------------------------------------------------------------------ classification
def classification_report(
    gold: Sequence[str], predicted: Sequence[str | None], labels: Sequence[str]
) -> dict[str, Any]:
    """Accuracy, per-class precision/recall/F1, macro averages and a confusion matrix.

    ``None`` predictions (invalid or missing output) count as wrong for every class and appear in
    the confusion matrix under the ``<invalid>`` column, so a model that fails to answer is not
    rewarded for it.
    """
    if len(gold) != len(predicted):
        raise ValueError("gold and predicted lengths differ")
    columns = [*labels, "<invalid>"]
    index = {label: i for i, label in enumerate(columns)}
    matrix = [[0] * len(columns) for _ in labels]
    for g, p in zip(gold, predicted, strict=True):
        matrix[index[g]][index[p] if p in index else index["<invalid>"]] += 1

    per_class: dict[str, dict[str, float]] = {}
    for i, label in enumerate(labels):
        tp = matrix[i][i]
        fp = sum(matrix[r][i] for r in range(len(labels)) if r != i)
        fn = sum(matrix[i]) - tp
        precision = tp / (tp + fp) if tp + fp else 0.0
        recall = tp / (tp + fn) if tp + fn else 0.0
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
        per_class[label] = {
            "precision": precision,
            "recall": recall,
            "f1": f1,
            "support": float(sum(matrix[i])),
        }
    present = [label for label in labels if per_class[label]["support"] > 0]
    correct = sum(1 for g, p in zip(gold, predicted, strict=True) if g == p)
    return {
        "n": len(gold),
        "accuracy": correct / len(gold) if gold else 0.0,
        "precision_macro": mean([per_class[c]["precision"] for c in present]),
        "recall_macro": mean([per_class[c]["recall"] for c in present]),
        "macro_f1": mean([per_class[c]["f1"] for c in present]),
        "per_class": per_class,
        "per_class_f1": {c: per_class[c]["f1"] for c in labels},
        "confusion": {"labels": list(labels), "columns": columns, "matrix": matrix},
        "valid_output_rate": mean([1.0 if p is not None else 0.0 for p in predicted]),
    }
