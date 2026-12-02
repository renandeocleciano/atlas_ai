"""In-memory adapters built from synthetic bundles: for unit tests and database-free runs.

They implement the same ports as the PostgreSQL adapters; contract tests run both against the
same expectations.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any

from atlas.application.ports import RetrievalQuery, RetrievedChunk
from atlas.domain.incidents import Incident
from atlas.domain.records import (
    DomainEvent,
    LedgerEntry,
    LogEntry,
    MetricSample,
    PaymentAttempt,
    StateSnapshot,
    TraceSpan,
)
from atlas.model_gateway.providers.local import tokenize
from atlas.retrieval.documents import chunk_document, discover, load_document
from atlas.retrieval.safety import detect_injection
from atlas.retrieval.search import Candidate
from atlas.synthetic.incidents import Bundle


class InMemoryIncidentData:
    def __init__(self, bundles: dict[str, Bundle]) -> None:
        self._by_id: dict[str, dict[str, Any]] = {}
        for bundle in bundles.values():
            files = bundle.as_files()
            self._by_id[bundle.incident["id"]] = {
                "incident": Incident.model_validate({**bundle.incident, "tenant_id": "default"}),
                "logs": [LogEntry.model_validate(x) for x in files["logs.json"]],
                "spans": [TraceSpan.model_validate(x) for x in files["spans.json"]],
                "metrics": [MetricSample.model_validate(x) for x in files["metrics.json"]],
                "payments": [PaymentAttempt.model_validate(x) for x in files["payments.json"]],
                "ledger": [LedgerEntry.model_validate(x) for x in files["ledger.json"]],
                "events": [DomainEvent.model_validate(x) for x in files["events.json"]],
                "snapshots": [StateSnapshot.model_validate(x) for x in files["snapshots.json"]],
            }

    def _data(self, incident_id: str) -> dict[str, Any]:
        return self._by_id.get(incident_id) or {
            k: [] for k in ("logs", "spans", "metrics", "payments", "ledger", "events", "snapshots")
        }

    def get_incident(self, incident_id: str) -> Incident | None:
        data = self._by_id.get(incident_id)
        return data["incident"] if data else None

    def data_inventory(self, incident_id: str) -> dict[str, int]:
        d = self._data(incident_id)
        return {
            "logs": len(d["logs"]),
            "spans": len(d["spans"]),
            "metrics": len(d["metrics"]),
            "payment_attempts": len(d["payments"]),
            "ledger_entries": len(d["ledger"]),
            "domain_events": len(d["events"]),
            "state_snapshots": len(d["snapshots"]),
        }

    def list_logs(
        self,
        incident_id: str,
        *,
        service: str | None = None,
        level: str | None = None,
        event: str | None = None,
        correlation_id: str | None = None,
        limit: int = 200,
    ) -> list[LogEntry]:
        rows = [
            x
            for x in self._data(incident_id)["logs"]
            if (service is None or x.service == service)
            and (level is None or x.level == level)
            and (event is None or x.event == event)
            and (correlation_id is None or x.correlation_id == correlation_id)
        ]
        return sorted(rows, key=lambda x: (x.ts, x.id))[:limit]

    def list_spans(
        self,
        incident_id: str,
        *,
        trace_id: str | None = None,
        operation: str | None = None,
        limit: int = 200,
    ) -> list[TraceSpan]:
        rows = [
            x
            for x in self._data(incident_id)["spans"]
            if (trace_id is None or x.trace_id == trace_id)
            and (operation is None or x.operation == operation)
        ]
        return sorted(rows, key=lambda x: (x.start_ts, x.id))[:limit]

    def list_metrics(
        self, incident_id: str, *, metric: str | None = None, limit: int = 500
    ) -> list[MetricSample]:
        rows = [
            x for x in self._data(incident_id)["metrics"] if metric is None or x.metric == metric
        ]
        return sorted(rows, key=lambda x: (x.ts, x.id))[:limit]

    def list_payment_attempts(
        self, incident_id: str, *, order_id: str | None = None
    ) -> list[PaymentAttempt]:
        rows = [
            x
            for x in self._data(incident_id)["payments"]
            if order_id is None or x.order_id == order_id
        ]
        return sorted(rows, key=lambda x: (x.created_at, x.id))

    def list_ledger_entries(
        self, incident_id: str, *, order_id: str | None = None
    ) -> list[LedgerEntry]:
        rows = [
            x
            for x in self._data(incident_id)["ledger"]
            if order_id is None or x.order_id == order_id
        ]
        return sorted(rows, key=lambda x: (x.posted_at, x.id))

    def list_events(
        self,
        incident_id: str,
        *,
        aggregate_type: str | None = None,
        aggregate_id: str | None = None,
    ) -> list[DomainEvent]:
        rows = [
            x
            for x in self._data(incident_id)["events"]
            if (aggregate_type is None or x.aggregate_type == aggregate_type)
            and (aggregate_id is None or x.aggregate_id == aggregate_id)
        ]
        return sorted(rows, key=lambda x: (x.aggregate_id, x.aggregate_version))

    def list_state_snapshots(self, incident_id: str) -> list[StateSnapshot]:
        return list(self._data(incident_id)["snapshots"])


class InMemoryChunkStore:
    """Lexical (BM25) + vector (cosine) search over the corpus, without PostgreSQL.

    Used for unit tests and as a reference implementation the SQL store is compared against.
    """

    def __init__(
        self, root: Path, embed: Callable[[list[str]], list[list[float]]], model: str
    ) -> None:
        self.model = model
        self.chunks: list[RetrievedChunk] = []
        for path in discover(root):
            doc = load_document(path, root)
            for c in chunk_document(doc):
                self.chunks.append(
                    RetrievedChunk(
                        chunk_id=f"mem_{doc.checksum[:8]}_{c.index}",
                        document_id=doc.checksum[:16],
                        document_key=doc.doc_key,
                        title=doc.title,
                        source_path=doc.source_path,
                        doc_type=doc.doc_type,
                        service=doc.service,
                        version=doc.declared_version or 1,
                        section=c.section,
                        chunk_index=c.index,
                        content=c.content,
                        score=0.0,
                        lexical_rank=None,
                        vector_rank=None,
                        flagged_instructions=detect_injection(c.content),
                        status=doc.metadata.get("status"),
                    )
                )
        self.vectors = embed([f"{c.section or ''}\n{c.content}" for c in self.chunks])
        self.tokens = [Counter(tokenize(f"{c.section or ''} {c.content}")) for c in self.chunks]
        self.avg_len = sum(sum(t.values()) for t in self.tokens) / max(1, len(self.tokens))

    def _eligible(self, query: RetrievalQuery) -> list[int]:
        return [
            i
            for i, c in enumerate(self.chunks)
            if (not query.doc_types or c.doc_type in query.doc_types)
            and (not query.service or c.service in (query.service, None))
        ]

    def lexical_search(
        self, query: RetrievalQuery, terms: list[str], limit: int
    ) -> list[Candidate]:
        n = len(self.chunks)
        scores = []
        for i in self._eligible(query):
            tf = self.tokens[i]
            length = sum(tf.values())
            score = 0.0
            for term in set(terms):
                if not tf[term]:
                    continue
                df = sum(1 for t in self.tokens if t[term])
                idf = math.log(1 + (n - df + 0.5) / (df + 0.5))
                score += (
                    idf * tf[term] * 2.2 / (tf[term] + 1.2 * (0.25 + 0.75 * length / self.avg_len))
                )
            if score > 0:
                scores.append((score, i))
        scores.sort(key=lambda x: (-x[0], self.chunks[x[1]].chunk_id))
        return [Candidate(self.chunks[i], r + 1, s) for r, (s, i) in enumerate(scores[:limit])]

    def vector_search(
        self, query: RetrievalQuery, embedding: list[float], model: str, limit: int
    ) -> list[Candidate]:
        sims = [
            (sum(a * b for a, b in zip(embedding, self.vectors[i], strict=True)), i)
            for i in self._eligible(query)
        ]
        sims.sort(key=lambda x: (-x[0], self.chunks[x[1]].chunk_id))
        return [Candidate(self.chunks[i], r + 1, s) for r, (s, i) in enumerate(sims[:limit])]
