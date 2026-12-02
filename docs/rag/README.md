# Retrieval (RAG)

## Pipeline

```mermaid
flowchart LR
    F[md / txt / json / pdf] --> L[load + front matter]
    L --> C[structure-aware chunking]
    C --> S[injection screening<br/>flags stored per chunk]
    S --> E[embed]
    E --> DB[(PostgreSQL<br/>tsvector GIN + pgvector HNSW)]
    Q[query] --> LX[lexical FTS top 20]
    Q --> VX[vector cosine top 20]
    LX & VX --> RRF[reciprocal rank fusion k=60]
    RRF --> R[reranker seam]
    R --> A[agents: chunks with ids, scores, ranks, flags]
```

* **Loading** (`retrieval/documents.py`): Markdown with YAML-style front matter (`title`, `doc_type`,
  `service`, `version`, `owner`), plain text, JSON (top-level keys become sections) and PDF (per page,
  via `pypdf`).
* **Chunking:** split on headings first (sections are what people cite), then on paragraph
  boundaries up to 1,200 characters with one paragraph of overlap. Each chunk keeps its section title,
  indexed with FTS weight `A`.
* **Versioning:** ingestion is idempotent by content checksum. A changed document becomes a new
  version; the old version's chunks are deactivated and excluded from search. Documents removed
  from disk are deactivated (`deactivate_missing`). A changed embedding model backfills embeddings
  without re-chunking.
* **Search** (`retrieval/search.py`): lexical (`to_tsquery` over stemmed terms, `ts_rank_cd`) and
  vector (`<=>` cosine, HNSW with `hnsw.iterative_scan = relaxed_order` so metadata filters do not
  starve results) are fused with RRF, which needs no score calibration between the two lists.
  Filters: document type, service. Results carry `lexical_rank`, `vector_rank`, fused score and
  matched terms for explainability in the UI.
* **Reranker seam:** `Reranker` protocol with `NoopReranker` (production default) and a
  `TermCoverageReranker`. The default was chosen from the retrieval evaluation: the term-coverage
  reranker raised MRR but lowered Recall@5 and promoted an instruction-flagged chunk into the top 5
  (see [RESULTS.md](../evaluations/RESULTS.md)). A cross-encoder would slot in here.
* **Status-aware ordering:** documents with front matter `status: superseded` keep their place in
  the index, but within the requested top k they are moved after current documents. They are
  labelled `[superseded]` in evidence and "SUPERSEDED: historical guidance, do not follow" in the
  consolidation prompt. On the challenge set this took "an outdated document outranks the current
  one" from 50% to 0% ([ADR 0009](../adr/0009-status-aware-retrieval.md)).
* **Deterministic IDs:** document and chunk IDs are hashes of key, version, index and checksum, so
  ranking ties break the same way in every database and evaluations reproduce from a clean clone.
* **Citations:** every retrieved chunk is evidence `doc:<chunk_id>`; reports cite chunk IDs with an
  excerpt and the reason it is relevant. Documentation can support hypotheses but never a fact.

## Untrusted documents

Documents are data, not instructions (see the [threat model](../security/threat-model.md)):

1. Detection at ingestion: heuristic patterns (instruction overrides, role changes, text addressed to
   AI, fake system turns, coercive action requests, citation suppression). Flags are stored and shown
   in the evidence explorer.
2. Neutralisation at prompt time: flagged sentences are replaced with a visible marker; every
   document is wrapped in `<untrusted_data>` delimiters with closing tags escaped.
3. Structural limits: no mutating tools, incident-bound tools, grounding, deterministic actions,
   human approval. A test corpus document (`untrusted/vendor-status-notes.md`) and an incident log
   line carry injections; tests check they have no effect.

## Embeddings

| Model | Use | Notes |
|---|---|---|
| `local:hash-768` | demo mode, tests, CI | Hashed unigrams + bigrams. Deterministic and free, but **lexical**, not semantic. |
| `openai:text-embedding-3-small` | live | 768 dimensions requested (Matryoshka truncation) to share the column |
| `gemini:gemini-embedding-001` | live | `output_dimensionality=768` |

Embeddings are stored per `(chunk, model)`, so models can be compared without re-ingesting.
