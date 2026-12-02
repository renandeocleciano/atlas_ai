# ADR 0002: PostgreSQL + pgvector as the single datastore

Status: accepted · 2026-12

## Context

The system stores incidents and their telemetry, investigation state, LangGraph checkpoints, a job
queue, trace events, evidence, approvals and an audit log, plus document chunks with full-text and
vector indexes. The corpus is small (tens to low thousands of chunks). Reviewers must be able to run
everything locally with one `docker compose up`.

## Decision

Use PostgreSQL 17 with the pgvector extension for everything:

* relational data and JSONB payloads via SQLAlchemy 2 + Alembic;
* the job queue (`SELECT ... FOR UPDATE SKIP LOCKED`, leases on the database clock);
* LangGraph checkpoints (`langgraph-checkpoint-postgres`);
* hybrid retrieval: a generated `tsvector` (section weighted `A`) with GIN for lexical search and an
  HNSW cosine index for vectors, fused with RRF in application code.

## Alternatives

* **Dedicated vector database (Qdrant, Weaviate, Pinecone).** Better at very large scale and richer
  filtering; a second system to run, back up and keep consistent with relational metadata.
* **Redis / a message broker for jobs.** Lower latency, but adds a component whose durability must
  be configured; our throughput is a few jobs per minute.
* **Elasticsearch/OpenSearch for lexical search.** Better analysers; another cluster.

## Consequences

* One backup, one connection pool, transactional writes across queue, state and evidence.
* Version-aware ingestion (new document versions deactivate old chunks) is a simple transaction.
* Lexical search quality is bounded by Postgres FTS (English stemming, no synonyms); the reranker
  seam exists for improvement.

## Trade-offs

We trade peak vector-search scale and specialised search features for operational simplicity and
transactional consistency. The `ChunkStore` port keeps the door open: an external vector store
would be a new adapter, not a rewrite. Revisit if the corpus exceeds ~10^6 chunks or queue
throughput needs sub-second dispatch at high volume.
