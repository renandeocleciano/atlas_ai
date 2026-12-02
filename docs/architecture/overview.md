# Architecture Overview

> Status: living document. Every section states what is **implemented** versus **planned**.
> The source of truth for behaviour is the code and its tests; this document explains intent.

## 1. Shape of the system

Atlas AI is a **modular monolith** with two long-running processes that share one Python codebase
and one PostgreSQL database:

| Process | Responsibility | Why it is separate |
|---|---|---|
| `api` (FastAPI) | HTTP API, request validation, enqueueing investigations, approvals | Must stay responsive; must never run a multi-minute LLM workflow inside a request |
| `investigation_worker` | Claims queued investigations and runs the LangGraph workflow with durable checkpoints | Long-running, crash-prone (network, provider limits), needs leases and resume semantics |
| `web` (Next.js) | Engineering dashboard | Separate runtime (Node) |

There is no message broker. PostgreSQL is the queue (`SELECT … FOR UPDATE SKIP LOCKED` + leases),
the checkpoint store (LangGraph `PostgresSaver`), the vector store (pgvector), and the full-text
index (`tsvector`). See [ADR-0002](../adr/0002-postgresql-and-pgvector.md) and
[ADR-0003](../adr/0003-modular-monolith.md).

```mermaid
flowchart LR
    subgraph Clients
        UI[Next.js dashboard]
        CLI[atlas CLI<br/>seed / ingest / evaluate / fine-tune]
    end

    subgraph API[apps/api - FastAPI]
        R[Routers v1] --> AS[Application services]
    end

    subgraph Worker[workers/investigation_worker]
        Q[Job claimer<br/>lease + heartbeat] --> G[LangGraph workflow]
    end

    subgraph Core[packages/atlas]
        D[domain<br/>pure rules + invariants]
        A[application<br/>ports, tools, services]
        AG[agents<br/>graph + nodes]
        RT[retrieval<br/>chunking, hybrid search]
        MG[model_gateway<br/>routing, retries, cost]
        INF[infrastructure<br/>SQLAlchemy adapters]
    end

    PG[(PostgreSQL 17<br/>+ pgvector)]
    LLM[[OpenAI / Gemini<br/>or deterministic demo provider]]

    UI -->|HTTP polling| R
    CLI --> AS
    AS -->|enqueue| PG
    Q -->|claim SKIP LOCKED| PG
    G --> AG
    AG --> A --> D
    AG --> RT
    AG --> MG --> LLM
    INF --> PG
    G -->|checkpoints| PG
```

## 2. Dependency direction

```mermaid
flowchart TB
    api[apps/api] --> application
    worker[workers] --> agents
    agents --> application
    agents --> model_gateway
    agents --> retrieval
    retrieval --> application
    application --> domain
    infrastructure --> application
    infrastructure --> domain
    model_gateway --> shared
    domain --> shared
```

Rules (enforced by `import-linter`, see `pyproject.toml`):

- `atlas.domain` imports nothing from Atlas except `atlas.shared`, and no framework (no FastAPI,
  SQLAlchemy, LangGraph, provider SDKs).
- `atlas.application` defines **ports** (Python `Protocol`s) only where there is more than one real
  implementation or a test double is needed: data access for tools, document search, model gateway,
  trace recording, job queue.
- `atlas.infrastructure` implements those ports. Nothing inside imports `infrastructure` except the
  composition roots (`apps/api`, `workers`, `atlas.cli`).

## 3. Investigation workflow (LangGraph)

```mermaid
flowchart LR
    START((start)) --> intake[intake<br/>load incident, classify]
    intake --> plan[supervisor: plan]
    plan -->|Send| tel[telemetry agent]
    plan -->|Send| txn[transaction agent]
    plan -->|Send| ret[retrieval agent]
    tel --> consolidate[supervisor: consolidate]
    txn --> consolidate
    ret --> consolidate
    consolidate -->|missing evidence<br/>and budget left| plan
    consolidate --> validate[risk & validation agent]
    validate --> report[report agent]
    report --> END((end))
```

- **State** is a typed `TypedDict`; list fields written by parallel branches use additive reducers so
  concurrent branches never overwrite each other.
- **Facts** are produced by deterministic analysers (`atlas.domain.analysis`) — duplicate captures,
  ledger balance, event ordering by aggregate version, retry detection. **Hypotheses** and
  **recommendations** are produced by the model and must cite evidence IDs that exist in the
  investigation's evidence registry; the grounding check rejects anything else.
- **Checkpoints** are written after every super-step to PostgreSQL. A crashed worker's lease expires
  and another worker resumes the same `thread_id` from the last checkpoint.

## 4. Data model (core tables)

```mermaid
erDiagram
    incidents ||--o{ log_entries : has
    incidents ||--o{ trace_spans : has
    incidents ||--o{ payment_transactions : has
    incidents ||--o{ ledger_entries : has
    incidents ||--o{ domain_events : has
    incidents ||--o{ metric_samples : has
    incidents ||--o{ investigations : investigated_by
    investigations ||--|| investigation_jobs : scheduled_as
    investigations ||--o{ trace_events : emits
    investigations ||--o{ evidence_items : collects
    investigations ||--o{ approval_requests : proposes
    approval_requests ||--o| simulated_operations : executes_once_per_target
    documents ||--o{ document_chunks : split_into
    document_chunks ||--o{ chunk_embeddings : embedded_as
    evaluation_runs }o--|| model_registry : may_reference
```

Every incident-scoped table carries `incident_id`; tools receive a context bound to exactly one
incident and cannot query another (investigation-level isolation).

Keys that carry guarantees:

* `approval_requests` are unique per (investigation, action, parameters), so a resumed node cannot
  propose the same action twice.
* `simulated_operations` is keyed by the **operation target** (refund: sorted payment IDs;
  reconciliation: aggregate; otherwise order), not by approval. A second approval of the same
  operation, from a re-investigation or a concurrent request, is refused. Execution is at most once
  per target in this ledger; it is not exactly-once against an external provider.
* `documents` and `document_chunks` have deterministic IDs (hashes of key, version, chunk index and
  checksum). Ranking ties are broken by chunk ID, so the same corpus ranks identically in every
  database.

## 5. Modes

| Mode | Model provider | Purpose | What it proves |
|---|---|---|---|
| `demo` | `deterministic` rule-based provider, hash embeddings | Run the product with no API keys; CI | Plumbing, durability, grounding checks, UI. **Not** LLM reasoning quality |
| `live` | OpenAI / Gemini via the gateway | Real investigations and evaluations | LLM behaviour, cost, latency — only with real measured runs |

Every model output is stamped with the provider and model that produced it, and the UI shows it.
