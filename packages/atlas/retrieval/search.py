"""Hybrid retrieval: PostgreSQL full-text + pgvector, fused with Reciprocal Rank Fusion.

The store returns two independent ranked lists; fusion and reranking happen here in plain Python so
they are unit-testable and swappable without touching SQL.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Protocol

from atlas.application.ports import RetrievalQuery, RetrievedChunk
from atlas.model_gateway.providers.local import tokenize


@dataclass(frozen=True)
class Candidate:
    chunk: RetrievedChunk
    rank: int  # 1-based within its list.
    raw_score: float


class ChunkStore(Protocol):
    def lexical_search(
        self, query: RetrievalQuery, terms: list[str], limit: int
    ) -> list[Candidate]: ...

    def vector_search(
        self, query: RetrievalQuery, embedding: list[float], model: str, limit: int
    ) -> list[Candidate]: ...


def reciprocal_rank_fusion(
    ranked_lists: Sequence[Sequence[Candidate]],
    *,
    k: int = 60,
    weights: Sequence[float] | None = None,
) -> list[tuple[RetrievedChunk, float, list[int | None]]]:
    """Fuse ranked lists: score(d) = sum_i w_i / (k + rank_i(d)).

    RRF needs no score calibration between BM25-like and cosine scores, which is why it is the
    default. ``k=60`` is the value from Cormack et al. (2009). Returns (chunk, score, ranks per list).
    """
    weights = weights or [1.0] * len(ranked_lists)
    scores: dict[str, float] = {}
    chunks: dict[str, RetrievedChunk] = {}
    ranks: dict[str, list[int | None]] = {}
    for list_index, (candidates, weight) in enumerate(zip(ranked_lists, weights, strict=True)):
        for c in candidates:
            cid = c.chunk.chunk_id
            chunks.setdefault(cid, c.chunk)
            ranks.setdefault(cid, [None] * len(ranked_lists))[list_index] = c.rank
            scores[cid] = scores.get(cid, 0.0) + weight / (k + c.rank)
    ordered = sorted(scores, key=lambda cid: (-scores[cid], cid))
    return [(chunks[cid], scores[cid], ranks[cid]) for cid in ordered]


class Reranker(Protocol):
    name: str

    def rerank(self, query: str, chunks: list[RetrievedChunk]) -> list[RetrievedChunk]: ...


class NoopReranker:
    name = "none"

    def rerank(self, query: str, chunks: list[RetrievedChunk]) -> list[RetrievedChunk]:
        return chunks


class TermCoverageReranker:
    """Deterministic reranker: prefers chunks covering more *distinct* query terms, with a bonus
    when the section title matches. Stable tie-break on the fused order."""

    name = "term_coverage"

    def rerank(self, query: str, chunks: list[RetrievedChunk]) -> list[RetrievedChunk]:
        terms = set(tokenize(query))
        if not terms:
            return chunks

        def key(item: tuple[int, RetrievedChunk]) -> tuple[float, int]:
            position, chunk = item
            body = set(tokenize(chunk.content))
            title = set(tokenize(chunk.section or ""))
            coverage = len(terms & body) / len(terms)
            return (-(coverage + 0.5 * len(terms & title) / len(terms)), position)

        return [chunk for _, chunk in sorted(enumerate(chunks), key=key)]


EmbedFn = Callable[[list[str]], list[list[float]]]


class HybridSearch:
    """Implements the ``DocumentSearch`` port."""

    def __init__(
        self,
        store: ChunkStore,
        embed: EmbedFn,
        embedding_model: str,
        *,
        reranker: Reranker | None = None,
        candidates_per_list: int = 20,
        rrf_k: int = 60,
        use_lexical: bool = True,
        use_vector: bool = True,
        demote_superseded: bool = False,
    ) -> None:
        self.store = store
        self.embed = embed
        self.embedding_model = embedding_model
        self.reranker = reranker or NoopReranker()
        self.candidates_per_list = candidates_per_list
        self.rrf_k = rrf_k
        self.use_lexical = use_lexical
        self.use_vector = use_vector
        self.demote_superseded = demote_superseded
        self.last_latency_ms: float = 0.0

    def search(self, query: RetrievalQuery) -> list[RetrievedChunk]:
        started = time.perf_counter()
        terms = tokenize(query.text)
        lists: list[list[Candidate]] = []
        if self.use_lexical:
            lists.append(self.store.lexical_search(query, terms, self.candidates_per_list))
        if self.use_vector:
            vector = self.embed([query.text])[0]
            lists.append(
                self.store.vector_search(
                    query, vector, self.embedding_model, self.candidates_per_list
                )
            )
        fused = reciprocal_rank_fusion(lists, k=self.rrf_k)
        results = []
        term_set = set(terms)
        for chunk, score, ranks in fused:
            lexical_rank = ranks[0] if self.use_lexical else None
            vector_rank = ranks[-1] if self.use_vector else None
            matched = sorted(term_set & set(tokenize(chunk.content + " " + (chunk.section or ""))))
            results.append(
                chunk.model_copy(
                    update={
                        "score": round(score, 6),
                        "lexical_rank": lexical_rank,
                        "vector_rank": vector_rank,
                        "matched_terms": matched,
                    }
                )
            )
        results = self.reranker.rerank(query.text, results)[: query.k]
        if self.demote_superseded:
            # Stable partition *within the top k*: a superseded document that earned a place stays
            # visible (an agent may need to see that guidance changed) but never outranks current
            # guidance. Partitioning before truncation would silently drop it instead.
            results = [r for r in results if r.status != "superseded"] + [
                r for r in results if r.status == "superseded"
            ]
        self.last_latency_ms = (time.perf_counter() - started) * 1000
        return results
