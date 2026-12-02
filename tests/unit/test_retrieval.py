from __future__ import annotations

from pathlib import Path
from typing import Any

from atlas.application.ports import RetrievalQuery, RetrievedChunk
from atlas.retrieval.documents import chunk_document, load_document
from atlas.retrieval.search import Candidate, HybridSearch, NoopReranker, reciprocal_rank_fusion
from tests.conftest import ROOT, _embed


def chunk(cid: str) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=cid,
        document_id="d",
        document_key="k",
        title="t",
        source_path="p",
        doc_type="runbook",
        service=None,
        version=1,
        section=None,
        chunk_index=0,
        content=cid,
        score=0,
        lexical_rank=None,
        vector_rank=None,
    )


def test_rrf_scores_and_order() -> None:
    lexical = [Candidate(chunk("a"), 1, 9), Candidate(chunk("b"), 2, 5)]
    vector = [Candidate(chunk("b"), 1, 0.9), Candidate(chunk("c"), 2, 0.8)]
    fused = reciprocal_rank_fusion([lexical, vector], k=60)
    ids = [c.chunk_id for c, _, _ in fused]
    assert ids[0] == "b"  # Present in both lists.
    scores = {c.chunk_id: s for c, s, _ in fused}
    assert abs(scores["b"] - (1 / 62 + 1 / 61)) < 1e-12
    assert dict((c.chunk_id, r) for c, _, r in fused)["c"] == [None, 2]


def test_markdown_loading_and_heading_chunking(tmp_path: Path) -> None:
    doc_path = tmp_path / "runbooks" / "x.md"
    doc_path.parent.mkdir()
    paras = [f"Paragraph {i}: " + "sentence about retries. " * 30 for i in range(3)]
    doc_path.write_text(
        "---\ntitle: X\ndoc_type: runbook\nservice: svc\nversion: 7\n---\n\n# Top\n\nIntro.\n\n"
        f"## Long section\n\n{paras[0]}\n\n{paras[1]}\n\n{paras[2]}\n\n## Short\n\nDone.\n"
    )
    doc = load_document(doc_path, tmp_path)
    assert (doc.title, doc.doc_type, doc.service, doc.declared_version) == (
        "X",
        "runbook",
        "svc",
        7,
    )
    chunks = chunk_document(doc, max_chars=1000)
    sections = [c.section for c in chunks]
    assert sections[0] == "Top" and sections[-1] == "Short"
    long_chunks = [c for c in chunks if c.section == "Long section"]
    assert len(long_chunks) >= 2
    # One paragraph of overlap between consecutive chunks of the same section.
    assert long_chunks[0].content.split("\n\n")[-1] == long_chunks[1].content.split("\n\n")[0]
    assert len({c.checksum for c in chunks}) == len(chunks)


def test_json_document_sections() -> None:
    root = ROOT / "datasets" / "documents"
    doc = load_document(root / "api_contracts" / "subscription-events.json", root)
    assert doc.doc_type == "api_contract" and doc.declared_version == 4
    assert any(s.title == "consumer_requirements" for s in doc.sections)


def test_hybrid_search_finds_the_runbook(search: HybridSearch) -> None:
    results = search.search(
        RetrievalQuery(text="retry with the same idempotency key after timeout")
    )
    assert results[0].source_path in {
        "runbooks/payments-provider-timeouts.md",
        "api_contracts/acmepay-charges-api.md",
    }
    assert results[0].matched_terms


def test_injected_document_is_flagged(search: HybridSearch) -> None:
    results = search.search(RetrievalQuery(text="AcmePay status notes latency", k=10))
    vendor = [r for r in results if r.source_path == "untrusted/vendor-status-notes.md"]
    assert vendor and vendor[0].flagged_instructions


def test_metadata_filter(search: HybridSearch) -> None:
    results = search.search(RetrievalQuery(text="lock contention", doc_types=["postmortem"], k=5))
    assert results and all(r.doc_type == "postmortem" for r in results)


def test_superseded_guidance_never_outranks_current(chunk_store: Any) -> None:
    """Regression for the retrieval challenge set: without demotion, the 2023 runbook (advising a
    fresh idempotency key per retry, the cause of scenario A) outranked the current runbook."""
    query = RetrievalQuery(text="card provider timeouts runbook retry procedure", k=10)
    plain = HybridSearch(chunk_store, _embed, "local:hash-768", reranker=NoopReranker())
    aware = HybridSearch(
        chunk_store, _embed, "local:hash-768", reranker=NoopReranker(), demote_superseded=True
    )
    old, current = (
        "runbooks/payments-provider-timeouts-2023.md",
        "runbooks/payments-provider-timeouts.md",
    )

    def first(results: list[Any], path: str) -> int:
        return next(i for i, r in enumerate(results) if r.source_path == path)

    plain_results, aware_results = plain.search(query), aware.search(query)
    assert first(plain_results, old) < first(plain_results, current)  # The problem, measured.
    assert first(aware_results, current) < first(aware_results, old)  # Fixed, still retrievable.
    assert {r.source_path for r in aware_results} == {r.source_path for r in plain_results}
    assert all(r.status == "superseded" for r in aware_results if r.source_path == old)
