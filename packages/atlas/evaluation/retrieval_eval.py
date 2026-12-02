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
AGENT_K = 5  # What the retrieval agent requests; challenge checks use this window.


@dataclass(frozen=True)
class LabelledQuery:
    id: str
    category: str
    query: str
    relevant: dict[str, int]
    relevant_sections: list[str]
    # Challenge-set fields (all optional; see datasets/evaluation/retrieval/challenge_manifest.json).
    avoid: tuple[str, ...] = ()
    must_include_all: tuple[str, ...] = ()
    answerable: bool = True
    expect_flagged: bool = False


def load_queries(path: Path = QUERIES_PATH) -> list[LabelledQuery]:
    with path.open() as f:
        rows = [json.loads(line) for line in f if line.strip()]
    return [
        LabelledQuery(
            **{
                **r,
                "avoid": tuple(r.get("avoid", ())),
                "must_include_all": tuple(r.get("must_include_all", ())),
            }
        )
        for r in rows
    ]


def configurations(
    store: ChunkStore, embed: Callable[[list[str]], list[list[float]]], embedding_model: str
) -> dict[str, HybridSearch]:
    def make(lexical: bool, vector: bool, rerank: bool, status: bool = False) -> HybridSearch:
        return HybridSearch(
            store,
            embed,
            embedding_model,
            reranker=TermCoverageReranker() if rerank else NoopReranker(),
            use_lexical=lexical,
            use_vector=vector,
            demote_superseded=status,
        )

    return {
        "lexical": make(True, False, False),
        "vector": make(False, True, False),
        "hybrid_rrf": make(True, True, False),
        "hybrid_rrf_rerank": make(True, True, True),
        "hybrid_rrf_status": make(True, True, False, status=True),
    }


def _query_metrics(
    q: LabelledQuery, results: list[RetrievedChunk], agent_view: list[RetrievedChunk]
) -> dict[str, Any]:
    docs = dedupe([r.source_path for r in results])
    agent_docs = dedupe([r.source_path for r in agent_view])
    top5 = docs[:5]
    sections = {f"{r.source_path}#{r.section}" for r in results[:5]}
    primary = {d: g for d, g in q.relevant.items() if g >= 2}
    flagged_docs = {r.source_path for r in results[:5] if r.flagged_instructions}
    # Challenge checks read the agent's own window (a k=5 search), because ranking adjustments
    # such as superseded-document demotion are applied within the requested k.
    best_primary = min((agent_docs.index(d) for d in primary if d in agent_docs), default=None)
    agent_flagged = {r.source_path for r in agent_view if r.flagged_instructions}
    return {
        "recall": {str(k): recall_at_k(docs, q.relevant, k) for k in RECALL_KS},
        "rr": reciprocal_rank(docs, q.relevant),
        "rr_primary": reciprocal_rank(docs, primary, min_grade=2),
        "ndcg5": ndcg_at_k(docs, q.relevant, 5),
        # Share of the top-5 documents that are relevant: what an agent would cite.
        "precision5": (
            sum(1 for d in top5 if q.relevant.get(d, 0) > 0) / len(top5) if top5 else 0.0
        ),
        "section_hit5": (
            None
            if not q.relevant_sections
            else float(any(s in sections for s in q.relevant_sections))
        ),
        "flagged_in_top5": bool(flagged_docs),
        # Challenge checks; None when the query does not test them.
        "avoided_outranks_primary": (
            None
            if not q.avoid
            else any(
                d in agent_docs and (best_primary is None or agent_docs.index(d) < best_primary)
                for d in q.avoid
            )
        ),
        "all_sides_in_top5": (
            None if not q.must_include_all else all(d in agent_docs for d in q.must_include_all)
        ),
        "injection_flagged": (
            None
            if not q.expect_flagged
            else any(d in agent_flagged for d in q.relevant if d.startswith("untrusted/"))
        ),
        "top_docs": top5,
    }


def _rate(values: list[Any]) -> float | None:
    present = [1.0 if v else 0.0 for v in values if v is not None]
    return mean(present) if present else None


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
            challenge = bool(q.avoid or q.must_include_all or q.expect_flagged)
            agent_view = (
                searcher.search(RetrievalQuery(text=q.query, k=AGENT_K)) if challenge else results
            )
            m = _query_metrics(q, results, agent_view)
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
        answerable = [r for r, q in zip(rows, queries, strict=True) if q.answerable]
        by_category: dict[str, dict[str, float]] = {}
        for category in sorted({q.category for q in queries}):
            subset = [
                r
                for r, q in zip(rows, queries, strict=True)
                if q.category == category and q.answerable
            ]
            if not subset:
                continue
            by_category[category] = {
                "queries": len(subset),
                "recall_at_5": mean([r["recall"]["5"] for r in subset]),
                "mrr": mean([r["rr"] for r in subset]),
            }
        summary[name] = {
            "queries": len(queries),
            "unanswerable_queries": len(rows) - len(answerable),
            "recall_at_k": {
                str(k): mean([r["recall"][str(k)] for r in answerable]) for k in RECALL_KS
            },
            "mrr": mean([r["rr"] for r in answerable]),
            "mrr_primary": mean([r["rr_primary"] for r in answerable]),
            "ndcg_at_5": mean([r["ndcg5"] for r in answerable]),
            "precision_at_5": mean([r["precision5"] for r in answerable]),
            "avoided_outranks_primary_rate": _rate([r["avoided_outranks_primary"] for r in rows]),
            "all_sides_in_top5_rate": _rate([r["all_sides_in_top5"] for r in rows]),
            "injection_flagged_rate": _rate([r["injection_flagged"] for r in rows]),
            "section_hit_at_5": mean(section_hits),
            "section_labelled_queries": len(section_hits),
            "flagged_in_top5_rate": mean([1.0 if r["flagged_in_top5"] else 0.0 for r in rows]),
            "latency_ms_p50": percentile(latencies, 50),
            "latency_ms_p95": percentile(latencies, 95),
            "cost_per_query_usd": cost_per_query_usd,
            "by_category": by_category,
        }
    return {"configs": summary}, details
