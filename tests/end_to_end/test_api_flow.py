"""Full path through the public API: start → worker → report → approval → simulated execution."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from atlas.bootstrap import Container
from atlas.domain.report import InvestigationReport
from tests.conftest import INCIDENT_A, INCIDENT_D
from tests.integration.conftest import drain, make_settings

pytestmark = [pytest.mark.e2e, pytest.mark.usefixtures("clean_investigations")]


@pytest.fixture
def client(db_url: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    from atlas_api import deps
    from atlas_api.main import create_app

    container = Container(make_settings())
    monkeypatch.setattr(deps, "get_container", lambda: container)
    for module in ("investigations", "approvals", "system", "documents"):
        mod = __import__(f"atlas_api.routers.{module}", fromlist=["get_container"])
        if hasattr(mod, "get_container"):
            monkeypatch.setattr(mod, "get_container", lambda: container)
    with TestClient(create_app()) as c:
        c.container = container  # type: ignore[attr-defined]
        yield c


def run(client: TestClient, incident: str) -> str:
    r = client.post(
        "/api/v1/investigations", json={"incident_id": incident, "variant": "multi_agent_rag"}
    )
    assert r.status_code == 202, r.text
    investigation_id: str = r.json()["id"]
    drain(client.container)  # type: ignore[attr-defined]
    return investigation_id


def test_investigation_report_and_trace(client: TestClient) -> None:
    investigation_id = run(client, INCIDENT_A)
    detail = client.get(f"/api/v1/investigations/{investigation_id}").json()
    assert detail["status"] == "completed"
    report = InvestigationReport.model_validate(
        client.get(f"/api/v1/investigations/{investigation_id}/report").json()
    )
    assert report.hypotheses[0].code == "RETRY_WITHOUT_IDEMPOTENCY_KEY"

    trace = client.get(f"/api/v1/investigations/{investigation_id}/trace").json()
    assert trace and [e["seq"] for e in trace] == sorted(e["seq"] for e in trace)
    later = client.get(
        f"/api/v1/investigations/{investigation_id}/trace", params={"after_seq": trace[-5]["seq"]}
    ).json()
    assert len(later) == 4

    graph = client.get(f"/api/v1/investigations/{investigation_id}/graph").json()
    statuses = {n["id"]: n["status"] for n in graph["nodes"]}
    assert statuses["report"] == "completed"

    cited = report.citations[0].evidence_id
    evidence = client.get(
        f"/api/v1/investigations/{investigation_id}/evidence", params={"ids": [cited]}
    ).json()
    assert evidence["items"][0]["evidence_id"] == cited


def test_approval_flow_with_reverification_and_idempotency(client: TestClient) -> None:
    investigation_id = run(client, INCIDENT_A)
    approvals = client.get(
        "/api/v1/approvals", params={"investigation_id": investigation_id}
    ).json()
    assert len(approvals) == 3 and {a["status"] for a in approvals} == {"pending"}
    target = approvals[0]

    # Cannot execute before a human approves.
    r = client.post(f"/api/v1/approvals/{target['id']}/execute", json={"actor": "ops"})
    assert r.status_code == 409

    r = client.post(
        f"/api/v1/approvals/{target['id']}/decision",
        json={"approver": "alice", "approve": True, "note": "verified"},
    )
    assert r.status_code == 200 and r.json()["status"] == "approved"
    # Decisions are final.
    r = client.post(
        f"/api/v1/approvals/{target['id']}/decision", json={"approver": "mallory", "approve": False}
    )
    assert r.status_code == 409

    first = client.post(f"/api/v1/approvals/{target['id']}/execute", json={"actor": "ops"})
    assert first.status_code == 200, first.text
    assert first.json()["status"] == "executed"
    assert first.json()["execution_result"]["simulated"] is True
    again = client.post(f"/api/v1/approvals/{target['id']}/execute", json={"actor": "ops"})
    # Idempotent: a repeat returns the same simulated operation instead of creating another.
    assert again.status_code == 200
    assert (
        again.json()["execution_result"]["operation_id"]
        == (first.json()["execution_result"]["operation_id"])
    )

    rejected = approvals[1]
    client.post(
        f"/api/v1/approvals/{rejected['id']}/decision", json={"approver": "alice", "approve": False}
    )
    assert (
        client.post(
            f"/api/v1/approvals/{rejected['id']}/execute", json={"actor": "ops"}
        ).status_code
        == 409
    )

    audit = client.get("/api/v1/audit", params={"subject_id": target["id"]}).json()
    actions = [a["action"] for a in audit]
    assert "approval.approved" in actions and actions.count("approval.executed") == 1


def test_negative_control_creates_no_approvals(client: TestClient) -> None:
    investigation_id = run(client, INCIDENT_D)
    assert (
        client.get("/api/v1/approvals", params={"investigation_id": investigation_id}).json() == []
    )


def test_validation_and_error_shapes(client: TestClient) -> None:
    r = client.post("/api/v1/investigations", json={"incident_id": "nope"})
    assert r.status_code == 404 and r.json()["error"]["code"] == "incident_not_found"
    r = client.post("/api/v1/investigations", json={"incident_id": INCIDENT_A, "variant": "magic"})
    assert r.status_code == 422
    r = client.post(
        "/api/v1/investigations", json={"incident_id": INCIDENT_A, "budget": {"max_cost_usd": 1000}}
    )
    assert r.status_code == 422  # Outside the schema bounds.
    r = client.post(
        "/api/v1/investigations", json={"incident_id": INCIDENT_A, "budget": {"max_cost_usd": 25}}
    )
    assert r.status_code == 202
    detail = client.get(f"/api/v1/investigations/{r.json()['id']}").json()
    assert float(detail["budget"]["max_cost_usd"]) <= 1.0  # Overrides can only tighten limits.
    assert client.get("/api/v1/incidents/x/records/passwords").status_code in {404, 422}


def test_write_token_enforced_when_configured(client: TestClient) -> None:
    client.container.settings.api_token = SecretStr("s3cret")  # type: ignore[attr-defined]
    try:
        body = {"incident_id": INCIDENT_A}
        assert client.post("/api/v1/investigations", json=body).status_code == 401
        ok = client.post(
            "/api/v1/investigations", json=body, headers={"Authorization": "Bearer s3cret"}
        )
        assert ok.status_code == 202
        assert client.get("/api/v1/incidents").status_code == 200  # Reads stay open.
    finally:
        client.container.settings.api_token = None  # type: ignore[attr-defined]


def test_retrieval_endpoint_modes(client: TestClient) -> None:
    for mode in ("hybrid", "lexical", "vector"):
        r = client.post(
            "/api/v1/retrieval/query",
            json={"text": "hot row lock contention inventory", "k": 3, "mode": mode},
        )
        assert r.status_code == 200, r.text
        assert len(r.json()["results"]) == 3


def test_same_refund_cannot_execute_twice_across_investigations(client: TestClient) -> None:
    """Re-investigating an incident proposes the same refund again. Approving and executing both
    must not refund the same duplicate payment twice: execution is keyed by the money it moves."""
    executed = []
    for _ in range(2):
        investigation_id = run(client, INCIDENT_A)
        approvals = client.get(
            "/api/v1/approvals", params={"investigation_id": investigation_id}
        ).json()
        refund = next(a for a in approvals if a["action_type"] == "simulated_refund")
        client.post(
            f"/api/v1/approvals/{refund['id']}/decision",
            json={"approver": "alice", "approve": True},
        )
        r = client.post(f"/api/v1/approvals/{refund['id']}/execute", json={"actor": "ops"})
        assert r.status_code == 200, r.text
        executed.append(r.json())

    first, second = executed
    assert first["status"] == "executed"
    assert first["execution_result"]["status"] == "simulated_success"
    assert second["status"] == "execution_failed"
    assert second["execution_result"]["status"] == "refused"
    assert first["id"] in second["execution_result"]["reason"]
