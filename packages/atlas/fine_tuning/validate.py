"""Dataset validation. Fails loudly; a training run must not start on a dataset that fails.

Checks
------
* every label parses as :class:`IncidentClassification`
* every category appears in every split
* no exact duplicate text across splits
* no near-duplicate across splits (character 5-gram Jaccard >= ``NEAR_DUP_THRESHOLD``)
* no family appears in more than one split (group split integrity)
* no example is a near-duplicate of an investigation scenario description (those incidents are
  classified during investigation evaluation)
* no secrets / PII patterns (the redaction patterns from observability)
* length bounds
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from atlas.domain.incidents import IncidentCategory
from atlas.fine_tuning.dataset import Example
from atlas.shared.observability import redact

NEAR_DUP_THRESHOLD = 0.85
SCENARIO_THRESHOLD = 0.5
MAX_CHARS = 1500


def shingles(text: str, n: int = 5) -> set[str]:
    t = " ".join(text.lower().split())
    return {t[i : i + n] for i in range(max(1, len(t) - n + 1))}


def jaccard(a: set[str], b: set[str]) -> float:
    return len(a & b) / len(a | b) if a or b else 0.0


@dataclass
class ValidationReport:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    stats: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.errors


def validate(examples: list[Example], scenario_texts: list[str]) -> ValidationReport:
    report = ValidationReport()
    by_split: dict[str, list[Example]] = defaultdict(list)
    for e in examples:
        by_split[e.split].append(e)

    for split in ("train", "valid", "test"):
        present = {e.label.category for e in by_split[split]}
        missing = set(IncidentCategory) - present
        if missing:
            report.errors.append(f"{split}: categories missing: {sorted(m.value for m in missing)}")

    family_splits: dict[str, set[str]] = defaultdict(set)
    for e in examples:
        family_splits[e.provenance["family"]].add(e.split)
    for family, splits in family_splits.items():
        if len(splits) > 1:
            report.errors.append(f"family {family} appears in several splits: {sorted(splits)}")

    texts: dict[str, str] = {}
    for e in examples:
        key = " ".join(e.text.lower().split())
        if key in texts and texts[key] != e.split:
            report.errors.append(f"exact duplicate across splits: {e.id}")
        texts.setdefault(key, e.split)
        if len(e.text) > MAX_CHARS:
            report.errors.append(f"{e.id}: text longer than {MAX_CHARS} chars")
        if redact(e.text) != e.text:
            report.errors.append(f"{e.id}: contains a secret/PII-like pattern")

    # Near duplicates: compare held-out examples against train. O(n*m) is fine at this size.
    train_shingles = [(e.id, shingles(e.text)) for e in by_split["train"]]
    worst = 0.0
    for split in ("valid", "test"):
        for e in by_split[split]:
            s = shingles(e.text)
            for train_id, ts in train_shingles:
                score = jaccard(s, ts)
                worst = max(worst, score)
                if score >= NEAR_DUP_THRESHOLD:
                    report.errors.append(
                        f"near-duplicate ({score:.2f}) between {split} {e.id} and train {train_id}"
                    )
    report.stats["max_heldout_train_similarity"] = round(worst, 3)

    scenario_shingles = [shingles(t) for t in scenario_texts]
    scenario_worst = 0.0
    for e in examples:
        s = shingles(e.text)
        for ss in scenario_shingles:
            score = jaccard(s, ss)
            scenario_worst = max(scenario_worst, score)
            if score >= SCENARIO_THRESHOLD:
                report.errors.append(
                    f"{e.id} is too similar ({score:.2f}) to an evaluation scenario"
                )
    report.stats["max_scenario_similarity"] = round(scenario_worst, 3)

    report.stats["examples"] = {split: len(rows) for split, rows in by_split.items()}
    partial = sum(1 for e in examples if e.label.needs_more_evidence)
    report.stats["needs_more_evidence_examples"] = partial
    if partial / max(len(examples), 1) > 0.25:
        report.warnings.append("more than 25% of examples are partial; the model may over-abstain")
    return report
