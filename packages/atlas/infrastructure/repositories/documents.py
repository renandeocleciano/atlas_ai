"""Document versioning, chunk persistence and the two halves of hybrid search."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Select, func, select, text, update
from sqlalchemy.orm import Session

from atlas.application.ports import RetrievalQuery, RetrievedChunk
from atlas.infrastructure.db import session_scope
from atlas.infrastructure.orm import ChunkEmbeddingRow, DocumentChunkRow, DocumentRow
from atlas.retrieval.documents import Chunk, LoadedDocument
from atlas.retrieval.safety import detect_injection
from atlas.retrieval.search import Candidate
from atlas.shared.ids import stable_hash

_SAFE_TERM = re.compile(r"^[a-z0-9_]+$")


@dataclass(frozen=True)
class IngestOutcome:
    doc_key: str
    action: str  # created | new_version | unchanged | embedded
    version: int
    chunks: int


class SqlDocumentStore:
    def __init__(self, database_url: str) -> None:
        self._url = database_url

    # ------------------------------------------------------------------------------ ingestion
    def ingest(
        self,
        doc: LoadedDocument,
        chunks: list[Chunk],
        embed: Callable[[list[str]], list[list[float]]],
        embedding_model: str,
    ) -> IngestOutcome:
        """Idempotent by content checksum. A changed document becomes a new version; the previous
        version stays in the table (``is_current = false``) so old citations remain resolvable."""
        with session_scope(self._url) as s:
            current = s.scalars(
                select(DocumentRow)
                .where(DocumentRow.doc_key == doc.doc_key, DocumentRow.is_current.is_(True))
                .with_for_update()
            ).first()
            if current is not None and current.checksum == doc.checksum:
                missing = self._chunks_missing_embedding(s, current.id, embedding_model)
                if missing:
                    self._embed_chunks(s, missing, embed, embedding_model)
                    return IngestOutcome(doc.doc_key, "embedded", current.version, len(missing))
                return IngestOutcome(doc.doc_key, "unchanged", current.version, 0)

            if current is not None:
                current.is_current = False
                version = current.version + 1
                action = "new_version"
            else:
                last = s.scalar(
                    select(func.max(DocumentRow.version)).where(DocumentRow.doc_key == doc.doc_key)
                )
                version = (last or 0) + 1
                action = "created"
            version = max(version, doc.declared_version or 0)
            # Deterministic IDs: ranking ties are broken by chunk ID, so random IDs would make the
            # same corpus rank differently in different databases.
            row = DocumentRow(
                id="doc_"
                + stable_hash("document", doc.doc_key, str(version), doc.checksum, length=20),
                doc_key=doc.doc_key,
                version=version,
                title=doc.title,
                doc_type=doc.doc_type,
                service=doc.service,
                source_path=doc.source_path,
                checksum=doc.checksum,
                is_current=True,
                metadata_={**doc.metadata, "declared_version": doc.declared_version},
            )
            s.add(row)
            s.flush()
            chunk_rows = [
                DocumentChunkRow(
                    id="chk_" + stable_hash("chunk", row.id, str(c.index), c.checksum, length=20),
                    document_id=row.id,
                    chunk_index=c.index,
                    section=c.section,
                    page=c.page,
                    content=c.content,
                    checksum=c.checksum,
                    token_estimate=c.token_estimate,
                    flagged_instructions=detect_injection(c.content),
                )
                for c in chunks
            ]
            s.add_all(chunk_rows)
            s.flush()
            self._embed_chunks(s, chunk_rows, embed, embedding_model)
            return IngestOutcome(doc.doc_key, action, version, len(chunk_rows))

    @staticmethod
    def _chunks_missing_embedding(
        s: Session, document_id: str, model: str
    ) -> list[DocumentChunkRow]:
        embedded = select(ChunkEmbeddingRow.chunk_id).where(ChunkEmbeddingRow.model == model)
        return list(
            s.scalars(
                select(DocumentChunkRow).where(
                    DocumentChunkRow.document_id == document_id,
                    DocumentChunkRow.id.not_in(embedded),
                )
            )
        )

    @staticmethod
    def _embed_chunks(
        s: Session,
        rows: list[DocumentChunkRow],
        embed: Callable[[list[str]], list[list[float]]],
        model: str,
    ) -> None:
        batch = 64
        for start in range(0, len(rows), batch):
            part = rows[start : start + batch]
            vectors = embed([f"{r.section or ''}\n{r.content}" for r in part])
            s.add_all(
                ChunkEmbeddingRow(chunk_id=r.id, model=model, embedding=v)
                for r, v in zip(part, vectors, strict=True)
            )

    # -------------------------------------------------------------------------------- search
    @staticmethod
    def _filtered(q: Select[Any], query: RetrievalQuery) -> Select[Any]:
        q = q.where(DocumentRow.is_current.is_(True))
        if query.doc_types:
            q = q.where(DocumentRow.doc_type.in_(query.doc_types))
        if query.service:
            q = q.where((DocumentRow.service == query.service) | DocumentRow.service.is_(None))
        return q

    @staticmethod
    def _to_chunk(c: DocumentChunkRow, d: DocumentRow) -> RetrievedChunk:
        return RetrievedChunk(
            chunk_id=c.id,
            document_id=d.id,
            document_key=d.doc_key,
            title=d.title,
            source_path=d.source_path,
            doc_type=d.doc_type,
            service=d.service,
            version=d.version,
            section=c.section,
            chunk_index=c.chunk_index,
            content=c.content,
            score=0.0,
            lexical_rank=None,
            vector_rank=None,
            flagged_instructions=list(c.flagged_instructions or []),
            status=(d.metadata_ or {}).get("status"),
        )

    def lexical_search(
        self, query: RetrievalQuery, terms: list[str], limit: int
    ) -> list[Candidate]:
        safe = [t for t in dict.fromkeys(terms) if _SAFE_TERM.match(t)][:32]
        if not safe:
            return []
        # OR semantics: websearch_to_tsquery would AND every term, which returns nothing for
        # descriptive natural-language queries. Ranking does the selection instead.
        tsquery = func.to_tsquery("english", " | ".join(safe))
        rank = func.ts_rank_cd(DocumentChunkRow.tsv, tsquery, 32).label("rank")
        q = (
            select(DocumentChunkRow, DocumentRow, rank)
            .join(DocumentRow, DocumentRow.id == DocumentChunkRow.document_id)
            .where(DocumentChunkRow.tsv.op("@@")(tsquery))
        )
        q = self._filtered(q, query).order_by(rank.desc(), DocumentChunkRow.id).limit(limit)
        with session_scope(self._url) as s:
            return [
                Candidate(self._to_chunk(c, d), i + 1, float(r))
                for i, (c, d, r) in enumerate(s.execute(q).all())
            ]

    def vector_search(
        self, query: RetrievalQuery, embedding: list[float], model: str, limit: int
    ) -> list[Candidate]:
        distance = ChunkEmbeddingRow.embedding.cosine_distance(embedding).label("distance")
        q = (
            select(DocumentChunkRow, DocumentRow, distance)
            .join(ChunkEmbeddingRow, ChunkEmbeddingRow.chunk_id == DocumentChunkRow.id)
            .join(DocumentRow, DocumentRow.id == DocumentChunkRow.document_id)
            .where(ChunkEmbeddingRow.model == model)
        )
        q = self._filtered(q, query).order_by(distance, DocumentChunkRow.id).limit(limit)
        with session_scope(self._url) as s:
            # With filters, HNSW may return fewer than `limit` rows; iterative scans relax that.
            s.execute(text("SET LOCAL hnsw.iterative_scan = relaxed_order"))
            return [
                Candidate(self._to_chunk(c, d), i + 1, 1.0 - float(dist))
                for i, (c, d, dist) in enumerate(s.execute(q).all())
            ]

    # ------------------------------------------------------------------------------ browsing
    def list_documents(self) -> list[dict[str, Any]]:
        with session_scope(self._url) as s:
            rows = s.execute(
                select(DocumentRow, func.count(DocumentChunkRow.id))
                .join(
                    DocumentChunkRow, DocumentChunkRow.document_id == DocumentRow.id, isouter=True
                )
                .group_by(DocumentRow.id)
                .order_by(DocumentRow.doc_key, DocumentRow.version.desc())
            ).all()
            return [
                {
                    "id": d.id,
                    "doc_key": d.doc_key,
                    "version": d.version,
                    "title": d.title,
                    "doc_type": d.doc_type,
                    "service": d.service,
                    "source_path": d.source_path,
                    "checksum": d.checksum,
                    "is_current": d.is_current,
                    "chunks": int(n),
                    "metadata": d.metadata_,
                    "created_at": d.created_at,
                }
                for d, n in rows
            ]

    def get_chunk(self, chunk_id: str) -> RetrievedChunk | None:
        with session_scope(self._url) as s:
            row = s.execute(
                select(DocumentChunkRow, DocumentRow)
                .join(DocumentRow, DocumentRow.id == DocumentChunkRow.document_id)
                .where(DocumentChunkRow.id == chunk_id)
            ).first()
            return self._to_chunk(row[0], row[1]) if row else None

    def get_document_chunks(self, document_id: str) -> list[RetrievedChunk]:
        with session_scope(self._url) as s:
            rows = s.execute(
                select(DocumentChunkRow, DocumentRow)
                .join(DocumentRow, DocumentRow.id == DocumentChunkRow.document_id)
                .where(DocumentRow.id == document_id)
                .order_by(DocumentChunkRow.chunk_index)
            ).all()
            return [self._to_chunk(c, d) for c, d in rows]

    def deactivate_missing(self, present_keys: set[str]) -> int:
        with session_scope(self._url) as s:
            result = s.execute(
                update(DocumentRow)
                .where(DocumentRow.is_current.is_(True), DocumentRow.doc_key.not_in(present_keys))
                .values(is_current=False)
            )
            return int(result.rowcount or 0)  # type: ignore[attr-defined]
