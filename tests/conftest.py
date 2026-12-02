"""Shared fixtures. Unit tests run with in-memory adapters and the deterministic provider; no
network, no database, no API keys."""

from __future__ import annotations

from collections.abc import Callable
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from atlas.agents.graph import build_graph, initial_state
from atlas.agents.policies import DEMO_POLICIES
from atlas.agents.runtime import WorkflowDeps
from atlas.application.ports import NullRecorder
from atlas.domain.investigation import WorkflowVariant
from atlas.model_gateway.budget import Budget, BudgetLimits
from atlas.model_gateway.gateway import ModelGateway, RetryPolicy, RoutingTable
from atlas.model_gateway.pricing import PriceTable
from atlas.model_gateway.providers.local import DeterministicProvider, HashEmbedder
from atlas.retrieval.search import HybridSearch, NoopReranker
from atlas.synthetic.incidents import Bundle, generate_all
from atlas.synthetic.memory import InMemoryChunkStore, InMemoryIncidentData

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config"

INCIDENT_A = "inc_a_duplicate_payment"
INCIDENT_B = "inc_b_out_of_order"
INCIDENT_C = "inc_c_db_contention"
INCIDENT_D = "inc_d_provider_latency"


@pytest.fixture(scope="session")
def bundles() -> dict[str, Bundle]:
    return generate_all()


@pytest.fixture(scope="session")
def reader(bundles: dict[str, Bundle]) -> InMemoryIncidentData:
    return InMemoryIncidentData(bundles)


def _embed(texts: list[str]) -> list[list[float]]:
    return HashEmbedder().embed(texts, "hash-768", 768)


@pytest.fixture(scope="session")
def chunk_store() -> InMemoryChunkStore:
    return InMemoryChunkStore(ROOT / "datasets" / "documents", _embed, "local:hash-768")


@pytest.fixture(scope="session")
def search(chunk_store: InMemoryChunkStore) -> HybridSearch:
    # Same ranking as production (bootstrap.Container.search).
    return HybridSearch(
        chunk_store, _embed, "local:hash-768", reranker=NoopReranker(), demote_superseded=True
    )


def demo_gateway(**providers: Any) -> ModelGateway:
    routing = RoutingTable.load(CONFIG / "model_routing.json", "demo")
    return ModelGateway(
        providers={"deterministic": DeterministicProvider(DEMO_POLICIES), **providers},
        routing=routing,
        prices=PriceTable.load(CONFIG / "model_pricing.json"),
        retry=RetryPolicy(max_attempts=3, base_delay_s=0),
        sleep=lambda _: None,
    )


def limits(**overrides: Any) -> BudgetLimits:
    base: dict[str, Any] = {
        "max_model_calls": 40,
        "max_total_tokens": 200_000,
        "max_cost_usd": Decimal("1"),
        "max_wall_seconds": 600.0,
    }
    base.update(overrides)
    return BudgetLimits(**base)


RunWorkflow = Callable[..., tuple[dict[str, Any], NullRecorder]]


@pytest.fixture
def run_workflow(reader: InMemoryIncidentData, search: HybridSearch) -> RunWorkflow:
    """Run a complete investigation in memory and return (final state, recorder)."""

    def run(
        incident_id: str,
        variant: WorkflowVariant = WorkflowVariant.MULTI_AGENT_RAG,
        *,
        gateway: ModelGateway | None = None,
        budget: BudgetLimits | None = None,
        search_override: Any = "default",
        reader_override: Any = None,
        classifier: Any = None,
        thread: str = "t1",
    ) -> tuple[dict[str, Any], NullRecorder]:
        recorder = NullRecorder()
        deps = WorkflowDeps(
            reader=reader_override or reader,
            recorder=recorder,
            gateway=gateway or demo_gateway(),
            budget=Budget(budget or limits()),
            search=search if search_override == "default" else search_override,
            classifier=classifier,
            evidence_lookup=lambda _, ids: {
                k: recorder.evidence[k] for k in ids if k in recorder.evidence
            },
        )
        graph = build_graph(deps, variant, InMemorySaver())
        final = graph.invoke(
            initial_state(f"inv_test_{incident_id}", incident_id, variant),
            {"configurable": {"thread_id": thread}},
        )
        return final, recorder

    return run
