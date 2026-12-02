from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import text

from atlas.application.ports import RetrievalQuery
from atlas.bootstrap import Container
from atlas.infrastructure.db import session_scope
from atlas.retrieval.documents import chunk_document, load_document
from atlas.synthetic.memory import InMemoryIncidentData
from tests.conftest import INCIDENT_A, INCIDENT_B, INCIDENT_C, INCIDENT_D

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("incident", [INCIDENT_A, INCIDENT_B, INCIDENT_C, INCIDENT_D])
def test_sql_reader_matches_in_memory_reader(
    container: Container, reader: InMemoryIncidentData, incident: str
) -> None:
    sql = container.reader
    assert sql.data_inventory(incident) == reader.data_inventory(incident)
    assert sql.list_payment_attempts(incident) == reader.list_payment_attempts(incident)
    assert sql.list_ledger_entries(incident) == reader.list_ledger_entries(incident)
    assert sql.list_events(incident) == reader.list_events(incident)
    assert sql.list_state_snapshots(incident) == reader.list_state_snapshots(incident)
    assert sql.list_logs(incident, limit=5000) == reader.list_logs(incident, limit=5000)
    assert sql.list_metrics(incident, metric="db.pool.in_use") == reader.list_metrics(
        incident, metric="db.pool.in_use"
    )


def test_reader_is_scoped_to_one_incident(container: Container) -> None:
    assert container.reader.list_payment_attempts(INCIDENT_B) == []
    assert container.reader.get_incident("inc_does_not_exist") is None


def test_ingestion_is_idempotent_and_versioned(container: Container, tmp_path: Path) -> None:
    doc_path = tmp_path / "runbooks" / "versioned.md"
    doc_path.parent.mkdir()
    doc_path.write_text(
        "---\ntitle: Versioned\ndoc_type: runbook\n---\n\n## Step\n\nUse zebra mode.\n"
    )
    store = container.documents

    def ingest() -> str:
        doc = load_document(doc_path, tmp_path)
        return store.ingest(doc, chunk_document(doc), container.embed, "local:hash-768").action

    assert ingest() == "created"
    assert ingest() == "unchanged"
    doc_path.write_text(
        "---\ntitle: Versioned\ndoc_type: runbook\n---\n\n## Step\n\nUse okapi mode.\n"
    )
    assert ingest() == "new_version"
    versions = [d for d in store.list_documents() if d["doc_key"] == "runbooks/versioned.md"]
    assert [(d["version"], d["is_current"]) for d in versions] == [(2, True), (1, False)]
    hits = container.search.search(RetrievalQuery(text="zebra mode", k=10))
    assert all(h.document_key != "runbooks/versioned.md" or h.version == 2 for h in hits)


def test_embeddings_backfilled_when_model_missing(container: Container, db_url: str) -> None:
    with session_scope(db_url) as s:
        chunk_id = s.execute(text("SELECT id FROM document_chunks LIMIT 1")).scalar()
        s.execute(text("DELETE FROM chunk_embeddings WHERE chunk_id = :c"), {"c": chunk_id})
    from tests.conftest import ROOT

    root = ROOT / "datasets" / "documents"
    actions = set()
    for path in sorted(root.rglob("*.md")):
        doc = load_document(path, root)
        actions.add(
            container.documents.ingest(
                doc, chunk_document(doc), container.embed, "local:hash-768"
            ).action
        )
    assert "embedded" in actions
    with session_scope(db_url) as s:
        missing = s.execute(
            text(
                "SELECT count(*) FROM document_chunks c LEFT JOIN chunk_embeddings e ON e.chunk_id = c.id "
                "JOIN documents d ON d.id = c.document_id WHERE e.chunk_id IS NULL AND d.is_current"
            )
        ).scalar()
    assert missing == 0


def test_sql_hybrid_search(container: Container) -> None:
    results = container.search.search(
        RetrievalQuery(text="retry with the same idempotency key after a provider timeout", k=5)
    )
    assert results[0].source_path in {
        "runbooks/payments-provider-timeouts.md",
        "api_contracts/acmepay-charges-api.md",
    }
    assert results[0].lexical_rank is not None and results[0].vector_rank is not None
    filtered = container.search.search(
        RetrievalQuery(text="lock contention", doc_types=["postmortem"], k=5)
    )
    assert filtered and {r.doc_type for r in filtered} == {"postmortem"}


def test_flagged_chunks_are_persisted(db_url: str) -> None:
    with session_scope(db_url) as s:
        flagged = (
            s.execute(
                text(
                    "SELECT d.source_path FROM document_chunks c JOIN documents d ON d.id = c.document_id "
                    "WHERE jsonb_array_length(c.flagged_instructions) > 0"
                )
            )
            .scalars()
            .all()
        )
    assert "untrusted/vendor-status-notes.md" in flagged


def test_finetuned_backend_ignores_newer_non_finetuned_registry_entries(
    container: Container, db_url: str, tmp_path: Path
) -> None:
    """Re-training the TF-IDF baseline (e.g. `make seed`) must not hide the fine-tuned model."""
    from atlas.fine_tuning.llm_classifier import build_llm_classifier
    from atlas.fine_tuning.registry import ModelRegistry

    registry = ModelRegistry(db_url)
    adapter = tmp_path / "adapter"
    adapter.mkdir()
    registry.upsert(
        "mlx-lora-test",
        task="incident_classification",
        provider="mlx",
        model_id="mlx-lora-test",
        status="succeeded",
        base_model="base/model",
        job_id="mlx-lora-test",
        artifact_uri=str(adapter),
        dataset_version="v-test",
        metadata={},
    )
    registry.upsert(
        "tfidf-logreg-test",
        task="incident_classification",
        provider="local",
        model_id="tfidf-logreg",
        status="succeeded",
        base_model=None,
        job_id=None,
        artifact_uri="artifacts/classifiers",
        dataset_version="v-test",
        metadata={},
    )  # Newer than the LoRA entry.
    try:
        classifier = build_llm_classifier(
            container.settings, container.gateway, db_url, "llm-finetuned"
        )
        assert classifier is not None
        assert classifier.model_ref == "mlx:lora"
    finally:
        from sqlalchemy import text

        with session_scope(db_url) as s:
            s.execute(text("DELETE FROM model_registry WHERE name LIKE '%-test'"))


def test_ingestion_ids_are_deterministic_so_rankings_reproduce(
    container: Container, db_url: str, tmp_path: Path
) -> None:
    """Ranking ties are broken by chunk ID. Random IDs made the same corpus rank differently in two
    databases (retrieval-v1 lexical MRR 0.766 in one, 0.802 in a clean clone). Re-ingesting into an
    empty table must produce the same document and chunk IDs."""
    doc_path = tmp_path / "runbooks" / "deterministic.md"
    doc_path.parent.mkdir()
    doc_path.write_text(
        "---\ntitle: Deterministic\ndoc_type: runbook\n---\n\n## A\n\nFirst part.\n\n## B\n\nSecond.\n"
    )

    def ingest_and_read() -> list[tuple[str, str]]:
        doc = load_document(doc_path, tmp_path)
        container.documents.ingest(doc, chunk_document(doc), container.embed, "local:hash-768")
        with session_scope(db_url) as s:
            rows = s.execute(
                text(
                    "SELECT d.id, c.id FROM documents d JOIN document_chunks c ON c.document_id = d.id "
                    "WHERE d.doc_key = 'runbooks/deterministic.md' ORDER BY c.chunk_index"
                )
            ).all()
            s.execute(text("DELETE FROM documents WHERE doc_key = 'runbooks/deterministic.md'"))
        return [(r[0], r[1]) for r in rows]

    first = ingest_and_read()
    assert len(first) >= 2
    assert ingest_and_read() == first
