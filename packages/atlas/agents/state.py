"""LangGraph state for an investigation.

Fields written by parallel specialists use additive reducers, so concurrent branches append to the
same list instead of overwriting each other. Fields with no reducer are written by exactly one
node per super-step (the supervisor, the validator or the report agent).

Values are plain JSON-compatible dicts so checkpoints stay readable and version-tolerant.
"""

from __future__ import annotations

import operator
from typing import Annotated, Any, TypedDict


class InvestigationState(TypedDict, total=False):
    investigation_id: str
    incident_id: str
    variant: str
    incident: dict[str, Any]
    inventory: dict[str, int]
    classification: dict[str, Any] | None
    round: int
    plan: dict[str, Any] | None
    requested_queries: list[str]
    agent_results: Annotated[list[dict[str, Any]], operator.add]
    evidence_ids: Annotated[list[str], operator.add]
    provenance: Annotated[list[dict[str, str]], operator.add]
    hypotheses: list[dict[str, Any]]
    missing_evidence: list[str]
    validation: dict[str, Any] | None
    rejected_claims: Annotated[list[dict[str, Any]], operator.add]
    budget_exhausted: bool
    report: dict[str, Any] | None


class SpecialistInput(TypedDict):
    """Payload sent to each specialist via ``Send``: only what that specialist needs."""

    investigation_id: str
    incident_id: str
    incident: dict[str, Any]
    task: dict[str, Any]
    variant: str


def facts_from(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[tuple[str, tuple[str, ...]]] = set()
    facts = []
    for result in results:
        for finding in result["findings"]:
            if finding["kind"] != "fact":
                continue
            key = (finding["code"], tuple(finding["evidence_ids"]))
            if key not in seen:
                seen.add(key)
                facts.append(finding)
    return facts


def specialist_hypotheses(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [f for r in results for f in r["findings"] if f["kind"] == "hypothesis"]


def documents_from(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    docs = []
    for result in results:
        for doc in result.get("extras", {}).get("documents", []):
            if doc["evidence_id"] not in seen:
                seen.add(doc["evidence_id"])
                docs.append(doc)
    return docs
