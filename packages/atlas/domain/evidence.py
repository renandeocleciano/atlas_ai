"""Evidence, findings and the grounding rules that connect them.

The central rule of Atlas: a claim is only as good as the evidence it cites, and a citation is only
valid if the evidence was actually collected during *this* investigation.

Three kinds of statement are kept distinct all the way to the report:

* ``FACT``       – directly observed in records, produced by deterministic analysis.
* ``HYPOTHESIS`` – an explanation consistent with facts; carries a confidence and may be wrong.
* ``RECOMMENDATION`` – a proposed action; never authorisation to act.
"""

from __future__ import annotations

from collections.abc import Iterable
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class EvidenceKind(StrEnum):
    LOG = "log"
    SPAN = "span"
    PAYMENT = "payment"
    LEDGER = "ledger"
    EVENT = "event"
    METRIC = "metric"
    SNAPSHOT = "snapshot"
    DOCUMENT = "doc"
    ANALYSIS = "analysis"  # Output of a deterministic check, e.g. a ledger balance computation.


class Evidence(BaseModel):
    """A piece of collected evidence. ``id`` is globally meaningful, e.g. ``log:lg_123``."""

    model_config = ConfigDict(frozen=True)

    id: str
    kind: EvidenceKind
    source: str  # Table, document path, or analyser name.
    summary: str
    excerpt: str | None = None
    collected_by: str  # Agent name.
    metadata: dict[str, Any] = Field(default_factory=dict)


class StatementKind(StrEnum):
    FACT = "fact"
    HYPOTHESIS = "hypothesis"
    RECOMMENDATION = "recommendation"


class Confidence(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class Finding(BaseModel):
    """A statement made by an agent, with the evidence it relies on."""

    model_config = ConfigDict(frozen=True)

    code: str  # Stable machine-readable label, e.g. DUPLICATE_CAPTURE.
    kind: StatementKind
    statement: str
    evidence_ids: list[str]
    confidence: Confidence = Confidence.MEDIUM
    agent: str
    details: dict[str, Any] = Field(default_factory=dict)


class GroundingIssue(BaseModel):
    model_config = ConfigDict(frozen=True)

    finding_code: str
    agent: str
    problem: str  # unknown_evidence | no_evidence | fact_without_observation


class GroundingResult(BaseModel):
    accepted: list[Finding]
    rejected: list[Finding]
    issues: list[GroundingIssue]

    @property
    def unsupported_rate(self) -> float:
        total = len(self.accepted) + len(self.rejected)
        return 0.0 if total == 0 else len(self.rejected) / total


_OBSERVATIONAL_KINDS = {
    EvidenceKind.LOG,
    EvidenceKind.SPAN,
    EvidenceKind.PAYMENT,
    EvidenceKind.LEDGER,
    EvidenceKind.EVENT,
    EvidenceKind.METRIC,
    EvidenceKind.SNAPSHOT,
    EvidenceKind.ANALYSIS,
}


def evidence_kind_of(evidence_id: str) -> EvidenceKind | None:
    prefix = evidence_id.split(":", 1)[0]
    try:
        return EvidenceKind(prefix)
    except ValueError:
        return None


def ground_findings(findings: Iterable[Finding], known_evidence_ids: set[str]) -> GroundingResult:
    """Accept only findings whose every citation refers to collected evidence.

    * A finding with **no** evidence is rejected (we do not accept bare assertions).
    * A finding citing **any** unknown ID is rejected outright, not trimmed: a fabricated citation
      is a signal that the rest of the statement is unreliable too.
    * A ``FACT`` must cite at least one observational record; documentation alone cannot establish
      that something happened in production.
    """
    accepted: list[Finding] = []
    rejected: list[Finding] = []
    issues: list[GroundingIssue] = []
    for finding in findings:
        problem: str | None = None
        if not finding.evidence_ids:
            problem = "no_evidence"
        elif any(eid not in known_evidence_ids for eid in finding.evidence_ids):
            problem = "unknown_evidence"
        elif finding.kind is StatementKind.FACT and not any(
            evidence_kind_of(eid) in _OBSERVATIONAL_KINDS for eid in finding.evidence_ids
        ):
            problem = "fact_without_observation"
        if problem is None:
            accepted.append(finding)
        else:
            rejected.append(finding)
            issues.append(
                GroundingIssue(finding_code=finding.code, agent=finding.agent, problem=problem)
            )
    return GroundingResult(accepted=accepted, rejected=rejected, issues=issues)
