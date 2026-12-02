from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends

from atlas.application.ports import RetrievalQuery
from atlas.retrieval.documents import chunk_document, load_document
from atlas.retrieval.search import HybridSearch, TermCoverageReranker
from atlas_api.deps import get_container, require_write_token
from atlas_api.schemas import IngestDocument, RetrievalRequest

router = APIRouter(prefix="/api/v1", tags=["documents", "retrieval"])


@router.get("/documents")
def list_documents() -> list[dict[str, Any]]:
    return get_container().documents.list_documents()


@router.get("/documents/{document_id}/chunks")
def document_chunks(document_id: str) -> list[dict[str, Any]]:
    chunks = get_container().documents.get_document_chunks(document_id)
    if not chunks:
        raise KeyError(f"document {document_id} not found")
    return [c.model_dump() for c in chunks]


@router.get("/chunks/{chunk_id}")
def chunk(chunk_id: str) -> dict[str, Any]:
    found = get_container().documents.get_chunk(chunk_id)
    if found is None:
        raise KeyError(f"chunk {chunk_id} not found")
    return found.model_dump()


@router.post("/documents", dependencies=[Depends(require_write_token)])
def ingest(body: IngestDocument) -> dict[str, Any]:
    """Ingest one uploaded text document (Markdown with optional front matter, text, or JSON)."""
    container = get_container()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        path = root / "uploads" / body.filename
        path.parent.mkdir()
        path.write_text(body.content)
        doc = load_document(path, root)
        outcome = container.documents.ingest(
            doc, chunk_document(doc), container.embed, container.settings.embedding_model
        )
    return {
        "doc_key": outcome.doc_key,
        "action": outcome.action,
        "version": outcome.version,
        "chunks": outcome.chunks,
    }


@router.post("/retrieval/query")
def query(body: RetrievalRequest) -> dict[str, Any]:
    container = get_container()
    search = HybridSearch(
        container.documents,
        container.embed,
        container.settings.embedding_model,
        reranker=TermCoverageReranker(),
        use_lexical=body.mode in {"hybrid", "lexical"},
        use_vector=body.mode in {"hybrid", "vector"},
    )
    results = search.search(
        RetrievalQuery(text=body.text, k=body.k, doc_types=body.doc_types, service=body.service)
    )
    return {
        "mode": body.mode,
        "embedding_model": container.settings.embedding_model,
        "latency_ms": round(search.last_latency_ms, 2),
        "results": [r.model_dump() for r in results],
    }
