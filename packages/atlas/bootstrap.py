"""Composition root: turns settings into wired adapters.

The only module (besides the API, worker and CLI entry points) allowed to import
``atlas.infrastructure``. Everything else receives its dependencies.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from functools import cached_property
from typing import Any

from atlas.agents.policies import DEMO_POLICIES
from atlas.agents.runtime import WorkflowDeps
from atlas.application.ports import IncidentClassifier
from atlas.domain.evidence import Evidence, EvidenceKind
from atlas.infrastructure.db import psycopg_url, session_scope
from atlas.infrastructure.orm import EMBEDDING_DIMENSIONS, EvidenceItemRow
from atlas.infrastructure.repositories.documents import SqlDocumentStore
from atlas.infrastructure.repositories.incident_data import SqlIncidentDataReader
from atlas.infrastructure.repositories.investigations import InvestigationRepository, JobQueue
from atlas.infrastructure.repositories.tracing import SqlTraceRecorder
from atlas.model_gateway.budget import Budget, BudgetLimits
from atlas.model_gateway.factory import build_gateway
from atlas.model_gateway.gateway import ModelGateway
from atlas.retrieval.search import HybridSearch, NoopReranker
from atlas.shared.config import Settings


@dataclass
class Container:
    settings: Settings

    @cached_property
    def gateway(self) -> ModelGateway:
        return build_gateway(self.settings, DEMO_POLICIES)

    @cached_property
    def reader(self) -> SqlIncidentDataReader:
        return SqlIncidentDataReader(self.settings.database_url)

    @cached_property
    def recorder(self) -> SqlTraceRecorder:
        return SqlTraceRecorder(self.settings.database_url)

    @cached_property
    def documents(self) -> SqlDocumentStore:
        return SqlDocumentStore(self.settings.database_url)

    @cached_property
    def investigations(self) -> InvestigationRepository:
        return InvestigationRepository(self.settings.database_url)

    @cached_property
    def queue(self) -> JobQueue:
        return JobQueue(
            self.settings.database_url, lease_seconds=self.settings.worker_lease_seconds
        )

    def embed(self, texts: list[str]) -> list[list[float]]:
        return self.gateway.embed(texts, self.settings.embedding_model, EMBEDDING_DIMENSIONS)

    @cached_property
    def search(self) -> HybridSearch:
        return HybridSearch(
            self.documents,
            self.embed,
            self.settings.embedding_model,
            # Plain RRF. The term-coverage reranker improved MRR in the retrieval evaluation but
            # lowered Recall@5 and promoted an instruction-flagged document into the top 5
            # (docs/evaluations/RESULTS.md); agents consume the top-k, so recall wins.
            reranker=NoopReranker(),
            # Superseded documents rank after current ones (ADR 0009): without this, a 2023
            # runbook advising fresh idempotency keys outranked the current one for half the
            # queries that test it.
            demote_superseded=True,
        )

    @cached_property
    def classifier(self) -> IncidentClassifier | None:
        from atlas.fine_tuning.classifiers import build_classifier

        built: IncidentClassifier | None = build_classifier(
            self.settings, self.gateway, self.settings.database_url
        )
        return built

    def budget_limits(self) -> BudgetLimits:
        s = self.settings
        return BudgetLimits(
            max_model_calls=s.max_model_calls,
            max_total_tokens=s.max_total_tokens,
            max_cost_usd=Decimal(str(s.max_cost_usd)),
            max_wall_seconds=float(s.max_wall_seconds),
        )

    def evidence_lookup(self, investigation_id: str, ids: list[str]) -> dict[str, Evidence]:
        if not ids:
            return {}
        with session_scope(self.settings.database_url) as s:
            rows = s.query(EvidenceItemRow).filter(
                EvidenceItemRow.investigation_id == investigation_id,
                EvidenceItemRow.evidence_id.in_(ids),
            )
            return {
                r.evidence_id: Evidence(
                    id=r.evidence_id,
                    kind=EvidenceKind(r.kind),
                    source=r.source,
                    summary=r.summary,
                    excerpt=r.excerpt,
                    collected_by=r.collected_by,
                    metadata=r.metadata_ or {},
                )
                for r in rows
            }

    def workflow_deps(
        self, investigation_id: str, *, attempt: int = 1, budget: dict[str, Any] | None = None
    ) -> WorkflowDeps:
        calls, tokens, cost = self.recorder.usage_totals(investigation_id)
        limits = self.budget_limits()
        if budget:
            limits = BudgetLimits(
                max_model_calls=int(budget.get("max_model_calls", limits.max_model_calls)),
                max_total_tokens=int(budget.get("max_total_tokens", limits.max_total_tokens)),
                max_cost_usd=Decimal(str(budget.get("max_cost_usd", limits.max_cost_usd))),
                max_wall_seconds=float(budget.get("max_wall_seconds", limits.max_wall_seconds)),
            )
        return WorkflowDeps(
            reader=self.reader,
            recorder=self.recorder,
            gateway=self.gateway,
            # Restored from persisted trace events: a resumed run cannot double-spend its budget.
            budget=Budget(limits, calls=calls, tokens=tokens, cost=cost),
            search=self.search,
            classifier=self.classifier,
            cancel_probe=self.investigations,
            evidence_lookup=self.evidence_lookup,
            attempt=attempt,
            max_rounds=self.settings.max_supervisor_rounds,
        )

    @property
    def checkpoint_url(self) -> str:
        return psycopg_url(self.settings.database_url)
