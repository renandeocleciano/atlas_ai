"""Retrieval evaluation: compares lexical, vector, hybrid (RRF) and hybrid + rerank on a labelled
query set, against the same PostgreSQL store the agents use.

Metrics per configuration: Recall@{1,3,5,10}, MRR (first relevant doc), MRR on primary documents
(grade 2), nDCG@5 (graded), section hit@5 (does a chunk from the answering section appear in the
top 5), rate of queries whose top 5 contain an instruction-flagged chunk, latency p50/p95, and cost
per query (0 for local embeddings; ``None`` when the embedding provider's usage is not metered).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from atlas.application.ports import RetrievalQuery, RetrievedChunk
from atlas.evaluation.metrics import (
    dedupe,
    mean,
    ndcg_at_k,
    percentile,
    recall_at_k,
    reciprocal_rank,
)
from atlas.retrieval.search import ChunkStore, HybridSearch, NoopReranker, TermCoverageReranker

QUERIES_PATH = Path("datasets") / "evaluation" / "retrieval" / "queries.jsonl"
RECALL_KS = (1, 3, 5, 10)
SEARCH_DEPTH = 10


@dataclass(frozen=True)
class LabelledQuery:
    id: str
    category: str
    query: str
    relevant: dict[str, int]
    relevant_sections: list[str]


def load_queries(path: Path = QUERIES_PATH) -> list[LabelledQuery]:
    with path.open() as f:
        return [LabelledQuery(**json.loads(line)) for line in f if line.strip()]


def configurations(
    store: ChunkStore, embed: Callable[[list[str]], list[list[float]]], embedding_model: str
) -> dict[str, HybridSearch]:
    def make(lexical: bool, vector: bool, rerank: bool) -> HybridSearch:
        return HybridSearch(
            store,
            embed,
            embedding_model,
            reranker=TermCoverageReranker() if rerank else NoopReranker(),
            use_lexical=lexical,
            use_vector=vector,
        )

    return {
        "lexical": make(True, False, False),
        "vector": make(False, True, False),
        "hybrid_rrf": make(True, True, False),
        "hybrid_rrf_rerank": make(True, True, True),
    }


def _query_metrics(q: LabelledQuery, results: list[RetrievedChunk]) -> dict[str, Any]:
    docs = dedupe([r.source_path for r in results])
    sections = {f"{r.source_path}#{r.section}" for r in results[:5]}
    primary = {d: g for d, g in q.relevant.items() if g >= 2}
    return {
        "recall": {str(k): recall_at_k(docs, q.relevant, k) for k in RECALL_KS},
        "rr": reciprocal_rank(docs, q.relevant),
        "rr_primary": reciprocal_rank(docs, primary, min_grade=2),
        "ndcg5": ndcg_at_k(docs, q.relevant, 5),
        "section_hit5": (
            None
            if not q.relevant_sections
            else float(any(s in sections for s in q.relevant_sections))
        ),
        "flagged_in_top5": any(r.flagged_instructions for r in results[:5]),
        "top_docs": docs[:5],
    }


def evaluate(
    searchers: dict[str, HybridSearch],
    queries: list[LabelledQuery],
    *,
    cost_per_query_usd: float | None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    summary: dict[str, Any] = {}
    details: list[dict[str, Any]] = []
    for name, searcher in searchers.items():
        rows = []
        latencies = []
        for q in queries:
            results = searcher.search(RetrievalQuery(text=q.query, k=SEARCH_DEPTH))
            latencies.append(searcher.last_latency_ms)
            m = _query_metrics(q, results)
            rows.append(m)
            details.append(
                {
                    "config": name,
                    "query_id": q.id,
                    "category": q.category,
                    "latency_ms": round(searcher.last_latency_ms, 2),
                    **m,
                }
            )
        section_hits = [r["section_hit5"] for r in rows if r["section_hit5"] is not None]
        by_category: dict[str, dict[str, float]] = {}
        for category in sorted({q.category for q in queries}):
            subset = [r for r, q in zip(rows, queries, strict=True) if q.category == category]
            by_category[category] = {
                "queries": len(subset),
                "recall_at_5": mean([r["recall"]["5"] for r in subset]),
                "mrr": mean([r["rr"] for r in subset]),
            }
        summary[name] = {
            "queries": len(queries),
            "recall_at_k": {str(k): mean([r["recall"][str(k)] for r in rows]) for k in RECALL_KS},
            "mrr": mean([r["rr"] for r in rows]),
            "mrr_primary": mean([r["rr_primary"] for r in rows]),
            "ndcg_at_5": mean([r["ndcg5"] for r in rows]),
            "section_hit_at_5": mean(section_hits),
            "section_labelled_queries": len(section_hits),
            "flagged_in_top5_rate": mean([1.0 if r["flagged_in_top5"] else 0.0 for r in rows]),
            "latency_ms_p50": percentile(latencies, 50),
            "latency_ms_p95": percentile(latencies, 95),
            "cost_per_query_usd": cost_per_query_usd,
            "by_category": by_category,
        }
    return {"configs": summary}, details
