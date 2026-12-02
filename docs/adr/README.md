# Architecture Decision Records

| ADR | Decision |
|---|---|
| [0001](0001-langgraph-for-orchestration.md) | LangGraph for explicit, checkpointed orchestration |
| [0002](0002-postgresql-and-pgvector.md) | PostgreSQL + pgvector as the single datastore (data, queue, checkpoints, vectors) |
| [0003](0003-modular-monolith.md) | Modular monolith with boundaries enforced by import contracts |
| [0004](0004-separate-retrieval-and-fine-tuning.md) | RAG for knowledge, fine-tuning only for the narrow classification task |
| [0005](0005-explicit-tool-permissions.md) | Typed, allowlisted, read-only tools per agent |
| [0006](0006-durable-checkpoints.md) | Durable checkpoints, leases and idempotent side effects |
| [0007](0007-when-multi-agent-is-justified.md) | When multi-agent orchestration is justified, and how it is measured |
| [0008](0008-deterministic-verification-for-money.md) | Deterministic verification and human approval for money movement |
| [0009](0009-status-aware-retrieval.md) | Superseded documents rank after current ones, labelled, never silently dropped |
