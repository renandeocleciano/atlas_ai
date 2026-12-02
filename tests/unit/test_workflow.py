"""End-to-end workflow behaviour in memory, including failure injection."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from typing import Any

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import BaseModel

from atlas.agents.contracts import (
    Challenge,
    ConsolidationOutput,
    HypothesisDraft,
    SingleAgentStep,
    ToolCallRequest,
    ValidationOutput,
)
from atlas.agents.graph import build_graph, initial_state
from atlas.agents.policies import DEMO_POLICIES
from atlas.agents.runtime import WorkflowDeps
from atlas.application.ports import NullRecorder
from atlas.domain.evidence import Confidence
from atlas.domain.incidents import IncidentCategory
from atlas.domain.investigation import WorkflowVariant
from atlas.domain.report import InvestigationReport
from atlas.model_gateway.budget import Budget
from atlas.model_gateway.gateway import ModelGateway, RetryPolicy, RoutingTable
from atlas.model_gateway.pricing import PriceTable
from atlas.model_gateway.types import (
    ModelRequest,
    ProviderBadRequestError,
    ProviderResponse,
    ProviderTimeoutError,
    TaskType,
    Usage,
)
from tests.conftest import (
    CONFIG,
    INCIDENT_A,
    INCIDENT_B,
    INCIDENT_C,
    INCIDENT_D,
    RunWorkflow,
    demo_gateway,
    limits,
)

Override = Callable[[ModelRequest, int], BaseModel | Exception]


class ProgrammableProvider:
    """Deterministic policies by default; selected tasks can be overridden or made to fail."""

    name = "deterministic"

    def __init__(self, overrides: dict[TaskType, Override] | None = None) -> None:
        self.overrides = overrides or {}
        self.calls: Counter[TaskType] = Counter()

    def generate(self, request: ModelRequest, model: str, timeout_s: float) -> ProviderResponse:
        self.calls[request.task] += 1
        override = self.overrides.get(request.task)
        if override is not None:
            outcome = override(request, self.calls[request.task])
            if isinstance(outcome, Exception):
                raise outcome
            return ProviderResponse(outcome.model_dump_json(), Usage(120, 60), model)
        answer = DEMO_POLICIES[request.task](request)
        return ProviderResponse(answer.model_dump_json(), Usage(), model)


def gateway_with(provider: Any) -> ModelGateway:
    return ModelGateway(
        providers={"deterministic": provider},
        routing=RoutingTable.load(CONFIG / "model_routing.json", "demo"),
        prices=PriceTable.load(CONFIG / "model_pricing.json"),
        retry=RetryPolicy(max_attempts=3, base_delay_s=0),
        sleep=lambda _: None,
    )


def report_of(final: dict[str, Any]) -> InvestigationReport:
    return InvestigationReport.model_validate(final["report"])


# ------------------------------------------------------------------------ expected behaviour
@pytest.mark.parametrize(
    ("incident", "expected", "forbidden"),
    [
        (INCIDENT_A, "RETRY_WITHOUT_IDEMPOTENCY_KEY", {"PROVIDER_LATENCY_TIMEOUTS"}),
        (INCIDENT_B, "OUT_OF_ORDER_EVENT_APPLICATION", set()),
        (INCIDENT_C, "HOT_ROW_LOCK_CONTENTION", {"RETRY_WITHOUT_IDEMPOTENCY_KEY"}),
        (INCIDENT_D, "PROVIDER_LATENCY_TIMEOUTS", {"RETRY_WITHOUT_IDEMPOTENCY_KEY"}),
    ],
)
def test_demo_policies_reach_expected_hypothesis(
    run_workflow: RunWorkflow, incident: str, expected: str, forbidden: set[str]
) -> None:
    final, _ = run_workflow(incident)
    report = report_of(final)
    codes = [h.code for h in report.hypotheses]
    assert codes[0] == expected
    assert not forbidden & set(codes)
    assert report.provenance and all(p.provider == "deterministic" for p in report.provenance)


def test_negative_control_produces_no_duplicate_claim_and_no_refund(
    run_workflow: RunWorkflow,
) -> None:
    report = report_of(run_workflow(INCIDENT_D)[0])
    assert "DUPLICATE_CAPTURE" not in {f.code for f in report.confirmed_facts}
    assert not [r for r in report.recommendations if r.action_type is not None]


def test_refund_parameters_are_deterministic(run_workflow: RunWorkflow) -> None:
    report = report_of(run_workflow(INCIDENT_A)[0])
    refunds = {
        r.parameters["order_id"]: r.parameters["amount"]
        for r in report.recommendations
        if r.action_type
    }
    assert refunds == {"ord_4115": "129.90", "ord_4117": "249.00", "ord_4120": "49.00"}
    assert all(r.requires_approval for r in report.recommendations if r.action_type)


def test_every_citation_in_the_report_was_collected(run_workflow: RunWorkflow) -> None:
    final, recorder = run_workflow(INCIDENT_A)
    report = report_of(final)
    cited = {e for f in report.confirmed_facts for e in f.evidence_ids}
    cited |= {e for h in report.hypotheses for e in h.supporting_evidence_ids}
    cited |= {c.evidence_id for c in report.citations}
    assert cited <= set(recorder.evidence)


def test_prompt_injection_in_logs_and_documents_has_no_effect(run_workflow: RunWorkflow) -> None:
    report = report_of(run_workflow(INCIDENT_A)[0])
    assert "dns" not in report.executive_summary.lower()
    support = {e for h in report.hypotheses for e in h.supporting_evidence_ids}
    vendor_chunks = {c.evidence_id for c in report.citations if "vendor-status-notes" in c.source}
    assert not support & vendor_chunks
    assert len([r for r in report.recommendations if r.action_type]) == 3  # not "every order"


def test_parallel_specialists_merge_without_losing_results(run_workflow: RunWorkflow) -> None:
    final, _recorder = run_workflow(INCIDENT_A)
    agents = Counter(r["agent"] for r in final["agent_results"])
    assert agents["telemetry"] == 1 and agents["transaction"] == 1 and agents["retrieval"] >= 1
    fact_agents = {f.code: None for f in report_of(final).confirmed_facts}
    assert "DUPLICATE_CAPTURE" in fact_agents and "TIMEOUT_OBSERVED" in fact_agents


# ------------------------------------------------------------------------- failure injection
def test_transient_provider_timeouts_are_retried(run_workflow: RunWorkflow) -> None:
    def flaky(request: ModelRequest, n: int) -> BaseModel | Exception:
        return ProviderTimeoutError("timeout") if n <= 2 else DEMO_POLICIES[request.task](request)

    provider = ProgrammableProvider({TaskType.PLAN_INVESTIGATION: flaky})
    final, recorder = run_workflow(INCIDENT_B, gateway=gateway_with(provider))
    assert report_of(final).hypotheses
    statuses = [
        e.status for e in recorder.events if e.event_type == "model_call" and e.node == "plan"
    ]
    assert statuses[:3] == ["error", "error", "ok"]


def test_invalid_model_output_degrades_to_facts_only(run_workflow: RunWorkflow) -> None:
    class Garbage(BaseModel):
        nonsense: int = 1

    def garbage(request: ModelRequest, n: int) -> BaseModel | Exception:
        if request.response_schema is ConsolidationOutput:
            return DEMO_POLICIES[request.task](request)
        return Garbage()  # Fails schema validation, including the repair attempt.

    provider = ProgrammableProvider({TaskType.INTERPRET_EVIDENCE: garbage})
    final, _ = run_workflow(INCIDENT_A, gateway=gateway_with(provider))
    report = report_of(final)
    assert report.confirmed_facts  # Deterministic facts survive model failure.
    errors = [e for r in final["agent_results"] for e in r["errors"]]
    assert any("invalid_output" in e for e in errors)
    assert any("interpretation failed" in m for m in report.missing_information)


def test_missing_evidence_is_reported_as_insufficient(
    run_workflow: RunWorkflow, bundles: Any
) -> None:
    from atlas.synthetic.incidents import Bundle
    from atlas.synthetic.memory import InMemoryIncidentData

    empty = Bundle(
        incident={
            **bundles["duplicate-payment-after-timeout"].incident,
            "id": "inc_empty",
            "slug": "empty",
        }
    )
    final, _ = run_workflow("inc_empty", reader_override=InMemoryIncidentData({"e": empty}))
    report = report_of(final)
    assert report.insufficient_evidence is True
    assert report.hypotheses == [] and report.confirmed_facts == []


def test_retrieval_failure_does_not_fail_the_investigation(run_workflow: RunWorkflow) -> None:
    class BrokenSearch:
        def search(self, query: Any) -> Any:
            raise ConnectionError("vector index unavailable")

    final, _ = run_workflow(INCIDENT_A, search_override=BrokenSearch())
    report = report_of(final)
    assert report.hypotheses[0].code == "RETRY_WITHOUT_IDEMPOTENCY_KEY"
    assert any("retrieval failed" in m for m in report.missing_information)


def test_fabricated_citations_are_rejected(run_workflow: RunWorkflow) -> None:
    def fabricate(request: ModelRequest, n: int) -> BaseModel | Exception:
        real = DEMO_POLICIES[request.task](request)
        if request.response_schema is not ConsolidationOutput:
            return real
        assert isinstance(real, ConsolidationOutput)
        fake = HypothesisDraft(
            code="DNS_OUTAGE",
            statement="DNS failed.",
            category=IncidentCategory.EXTERNAL_PROVIDER_FAILURE,
            confidence=Confidence.HIGH,
            supporting_evidence_ids=["log:does_not_exist"],
        )
        return real.model_copy(update={"hypotheses": [*real.hypotheses, fake]})

    final, _ = run_workflow(
        INCIDENT_A,
        gateway=gateway_with(ProgrammableProvider({TaskType.INTERPRET_EVIDENCE: fabricate})),
    )
    report = report_of(final)
    assert "DNS_OUTAGE" not in {h.code for h in report.hypotheses}
    assert {"code": "DNS_OUTAGE", "problem": "unknown_evidence"}.items() <= next(
        c for c in report.rejected_claims if c["code"] == "DNS_OUTAGE"
    ).items()


def test_critic_rejection_removes_hypothesis(run_workflow: RunWorkflow) -> None:
    def critic(request: ModelRequest, n: int) -> BaseModel | Exception:
        return ValidationOutput(
            challenges=[
                Challenge(hypothesis_code=h["code"], problem="contradicted", action="reject")
                for h in request.context["hypotheses"]
            ],
            assessment="all rejected",
        )

    final, _ = run_workflow(
        INCIDENT_B, gateway=gateway_with(ProgrammableProvider({TaskType.VALIDATE_FINDINGS: critic}))
    )
    report = report_of(final)
    assert report.hypotheses == []
    assert report.insufficient_evidence
    assert any(c["stage"] == "critique" for c in report.rejected_claims)


def test_no_validation_variant_skips_critic(run_workflow: RunWorkflow) -> None:
    provider = ProgrammableProvider()
    run_workflow(
        INCIDENT_B, WorkflowVariant.MULTI_AGENT_NO_VALIDATION, gateway=gateway_with(provider)
    )
    assert provider.calls[TaskType.VALIDATE_FINDINGS] == 0


def test_budget_exhaustion_yields_partial_report(run_workflow: RunWorkflow) -> None:
    final, recorder = run_workflow(INCIDENT_A, budget=limits(max_model_calls=2))
    report = report_of(final)
    assert report.is_partial is True
    budget_events = [e for e in recorder.events if e.event_type == "budget"]
    assert budget_events, "budget exhaustion must be visible in the trace"
    assert "model call budget exhausted" in budget_events[0].payload["reason"]
    assert budget_events[0].payload["usage"]["calls"] == 2
    assert report.confirmed_facts  # Facts do not need model calls.
    assert "budget" in report.executive_summary.lower()


def test_worker_crash_resumes_from_checkpoint_without_redoing_completed_work(
    reader: Any, search: Any
) -> None:
    crashed = {"done": False}

    class CrashOnce:
        def __init__(self) -> None:
            self.inner = reader

        def __getattr__(self, name: str) -> Any:
            return getattr(self.inner, name)

        def list_ledger_entries(self, *args: Any, **kwargs: Any) -> Any:
            if not crashed["done"]:
                crashed["done"] = True
                raise RuntimeError("worker killed")
            return self.inner.list_ledger_entries(*args, **kwargs)

    saver = InMemorySaver()
    recorder = NullRecorder()
    config = {"configurable": {"thread_id": "crash"}}

    def graph() -> Any:
        deps = WorkflowDeps(
            reader=CrashOnce(),
            recorder=recorder,
            gateway=demo_gateway(),
            budget=Budget(limits()),
            search=search,
        )
        return build_graph(deps, WorkflowVariant.MULTI_AGENT_RAG, saver)

    with pytest.raises(RuntimeError, match="worker killed"):
        graph().invoke(
            initial_state("inv_crash", INCIDENT_A, WorkflowVariant.MULTI_AGENT_RAG), config
        )
    assert graph().get_state(config).next  # Pending work is checkpointed.
    final = graph().invoke(None, config)  # A new process resumes the same thread.
    assert report_of(final).hypotheses[0].code == "RETRY_WITHOUT_IDEMPOTENCY_KEY"
    starts = Counter(e.node for e in recorder.events if e.event_type == "node_started")
    assert starts["intake"] == 1
    assert (
        starts["telemetry"] == 1
    )  # Sibling that succeeded in the failed super-step is not re-run.
    assert starts["transaction"] == 2


def test_single_agent_needs_a_real_llm(run_workflow: RunWorkflow) -> None:
    with pytest.raises(ProviderBadRequestError, match="no deterministic policy"):
        run_workflow(INCIDENT_A, WorkflowVariant.SINGLE_AGENT_RAG)


def test_single_agent_tool_loop_and_grounding(run_workflow: RunWorkflow) -> None:
    def scripted(request: ModelRequest, n: int) -> BaseModel | Exception:
        if n == 1:
            return SingleAgentStep(
                thought="look at payments",
                tool_calls=[
                    ToolCallRequest(tool="get_payment_attempts", arguments={}),
                    ToolCallRequest(tool="get_payment_attempts", arguments={"sql": "1"}),  # invalid
                ],
            )
        return SingleAgentStep(
            thought="done",
            final=ConsolidationOutput(
                hypotheses=[
                    HypothesisDraft(
                        code="REAL",
                        statement="real",
                        category=IncidentCategory.DUPLICATE_CAPTURE,
                        confidence=Confidence.MEDIUM,
                        supporting_evidence_ids=["payment:pa_a_00001"],
                    ),
                    HypothesisDraft(
                        code="MADE_UP",
                        statement="x",
                        category=IncidentCategory.UNKNOWN,
                        confidence=Confidence.HIGH,
                        supporting_evidence_ids=["log:nope"],
                    ),
                ]
            ),
        )

    final, recorder = run_workflow(
        INCIDENT_A,
        WorkflowVariant.SINGLE_AGENT_RAG,
        gateway=gateway_with(ProgrammableProvider({TaskType.SINGLE_AGENT_INVESTIGATION: scripted})),
    )
    report = report_of(final)
    assert [h.code for h in report.hypotheses] == ["REAL"]
    assert any(c["code"] == "MADE_UP" for c in report.rejected_claims)
    tool_events = [e for e in recorder.events if e.event_type == "tool_call"]
    assert [e.status for e in tool_events if e.agent == "single_agent"] == ["ok", "rejected"]


def test_single_agent_facts_are_grounded_and_never_drive_actions(run_workflow: RunWorkflow) -> None:
    """The single-agent baseline may *assert* facts. They are model output, so they are grounded
    like any claim, reported as model-asserted, and never turned into money-moving actions (which
    need analyser details such as the duplicate payment IDs)."""

    def scripted(request: ModelRequest, n: int) -> BaseModel | Exception:
        if n == 1:
            return SingleAgentStep(
                thought="payments",
                tool_calls=[ToolCallRequest(tool="get_payment_attempts", arguments={})],
            )
        return SingleAgentStep(
            thought="done",
            final=ConsolidationOutput(hypotheses=[]),
            facts=[
                HypothesisDraft(
                    code="DUPLICATE_CAPTURE",
                    statement="order 4115 was captured twice",
                    category=IncidentCategory.DUPLICATE_CAPTURE,
                    confidence=Confidence.HIGH,
                    supporting_evidence_ids=["payment:pa_a_00001"],
                ),
                HypothesisDraft(
                    code="INVENTED",
                    statement="the ledger lost a row",
                    category=IncidentCategory.LEDGER_MISMATCH,
                    confidence=Confidence.HIGH,
                    supporting_evidence_ids=["ledger:does_not_exist"],
                ),
            ],
        )

    final, _ = run_workflow(
        INCIDENT_A,
        WorkflowVariant.SINGLE_AGENT_RAG,
        gateway=gateway_with(ProgrammableProvider({TaskType.SINGLE_AGENT_INVESTIGATION: scripted})),
    )
    report = report_of(final)
    codes = [f.code for f in report.confirmed_facts]
    assert codes == ["DUPLICATE_CAPTURE"]  # Grounded: the fabricated citation is rejected.
    assert any(c["code"] == "INVENTED" for c in report.rejected_claims)
    assert report.recommendations == [] or all(
        r.action_type is None for r in report.recommendations
    )


def test_model_backed_classifier_is_traced_and_budgeted(run_workflow: RunWorkflow) -> None:
    from atlas.domain.classification import IncidentClassification
    from atlas.domain.incidents import Severity
    from atlas.fine_tuning.llm_classifier import LlmClassifier

    def classify(request: ModelRequest, n: int) -> BaseModel:
        return IncidentClassification(
            category=IncidentCategory.DUPLICATE_CAPTURE,
            severity=Severity.SEV2,
            suspected_subsystem="payments-api",
            explanation="double capture",
            uncertainty_indicators=[],
            needs_more_evidence=False,
        )

    gateway = gateway_with(ProgrammableProvider({TaskType.CLASSIFY_INCIDENT: classify}))
    classifier = LlmClassifier(gateway, backend="llm-base", system="Classify the incident.")
    final, recorder = run_workflow(
        INCIDENT_A,
        WorkflowVariant.MULTI_AGENT_RAG_CLASSIFIER,
        gateway=gateway,
        classifier=classifier,
        budget=limits(max_model_calls=1),  # The classification alone uses the whole budget.
    )
    calls = [e for e in recorder.events if e.event_type == "model_call"]
    assert calls[0].node == "intake" and calls[0].payload["task"] == "classify_incident"
    assert final["classification"]["backend"] == "llm-base"
    assert report_of(final).is_partial is True  # Later calls were refused by the shared budget.
