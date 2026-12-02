"""Contracts that other components (dashboard, providers, evaluation) rely on."""

from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest
from pydantic import BaseModel

from atlas.agents import contracts
from atlas.application.tools import TOOLS
from atlas.domain.classification import IncidentClassification
from atlas.domain.report import InvestigationReport
from tests.conftest import ROOT

EXPECTED_ROUTES = {
    ("GET", "/health"),
    ("GET", "/health/ready"),
    ("GET", "/api/v1/overview"),
    ("GET", "/api/v1/models"),
    ("GET", "/api/v1/incidents"),
    ("GET", "/api/v1/incidents/{incident_id}"),
    ("GET", "/api/v1/incidents/{incident_id}/records/{source}"),
    ("POST", "/api/v1/investigations"),
    ("GET", "/api/v1/investigations"),
    ("GET", "/api/v1/investigations/{investigation_id}"),
    ("POST", "/api/v1/investigations/{investigation_id}/cancel"),
    ("GET", "/api/v1/investigations/{investigation_id}/report"),
    ("GET", "/api/v1/investigations/{investigation_id}/trace"),
    ("GET", "/api/v1/investigations/{investigation_id}/evidence"),
    ("GET", "/api/v1/investigations/{investigation_id}/graph"),
    ("GET", "/api/v1/approvals"),
    ("POST", "/api/v1/approvals/{approval_id}/decision"),
    ("POST", "/api/v1/approvals/{approval_id}/execute"),
    ("GET", "/api/v1/audit"),
    ("GET", "/api/v1/documents"),
    ("POST", "/api/v1/retrieval/query"),
    ("GET", "/api/v1/evaluations"),
    ("GET", "/api/v1/evaluations/{run_id}"),
}


def test_api_surface_used_by_the_dashboard_exists() -> None:
    from atlas_api.main import create_app

    spec = create_app().openapi()
    routes = {(m.upper(), path) for path, ops in spec["paths"].items() for m in ops}
    assert routes >= EXPECTED_ROUTES, EXPECTED_ROUTES - routes
    mutating = {r for r in routes if r[0] in {"PUT", "PATCH", "DELETE"}}
    assert not mutating  # The API exposes no update/delete of evidence, reports or approvals.


MODEL_OUTPUTS: list[type[BaseModel]] = [
    contracts.InvestigationPlanOutput,
    contracts.InterpretationOutput,
    contracts.ConsolidationOutput,
    contracts.ValidationOutput,
    contracts.ReportNarrativeOutput,
    contracts.SingleAgentStep,
    IncidentClassification,
]


@pytest.mark.parametrize("schema", MODEL_OUTPUTS, ids=lambda s: s.__name__)
def test_model_output_schemas_are_closed_and_serialisable(schema: type[BaseModel]) -> None:
    js = schema.model_json_schema()
    json.dumps(js)
    assert js.get("additionalProperties") is False
    for name, definition in js.get("$defs", {}).items():
        if definition.get("type") == "object" and name not in {"ToolCallRequest"}:
            assert definition.get("additionalProperties") is False, name


def test_report_schema_separates_facts_hypotheses_and_recommendations() -> None:
    fields = InvestigationReport.model_fields
    for name in (
        "confirmed_facts",
        "hypotheses",
        "recommendations",
        "citations",
        "rejected_claims",
        "provenance",
        "missing_information",
        "uncertainties",
    ):
        assert name in fields


def test_tool_argument_schemas_reject_unknown_fields() -> None:
    for spec in TOOLS.values():
        assert spec.args_model.model_json_schema().get("additionalProperties") is False, spec.name


def test_runtime_code_never_reads_evaluation_answers() -> None:
    """Reference answers live in datasets/evaluation and must never reach a prompt. Only the
    evaluation package may reference that directory."""
    offenders = []
    for path in (ROOT / "packages" / "atlas").rglob("*.py"):
        if "evaluation" in path.parts:
            continue
        tree = ast.parse(path.read_text())
        docstrings = {
            id(n.body[0].value)
            for n in ast.walk(tree)
            if isinstance(n, ast.Module | ast.ClassDef | ast.FunctionDef)
            and n.body
            and isinstance(n.body[0], ast.Expr)
            and isinstance(n.body[0].value, ast.Constant)
        }
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Constant)
                and id(node) not in docstrings
                and isinstance(node.value, str)
                and ("datasets/evaluation" in node.value or "reference_answer" in node.value)
            ):
                offenders.append(str(path.relative_to(ROOT)))
    assert offenders == []


def test_pricing_entries_are_dated_and_sourced() -> None:
    prices = json.loads((ROOT / "config" / "model_pricing.json").read_text())
    for ref, entry in prices["models"].items():
        assert entry.get("as_of") and entry.get("source"), ref


def test_no_secrets_or_model_weights_tracked() -> None:
    ignored = (ROOT / ".gitignore").read_text()
    for pattern in (".env", "*.safetensors", "artifacts/models/"):
        assert pattern in ignored
    assert not list(Path(ROOT).glob(".env.*.local"))
