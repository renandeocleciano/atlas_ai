# Atlas AI: multi-agent incident intelligence

**Evidence before autonomy.** Atlas investigates production incidents in a payments platform (duplicate
charges, out-of-order events, database contention, provider failures). Specialised agents gather evidence
with least-privilege tools, deterministic analysers establish the facts, models propose hypotheses that must
cite that evidence, and any action that would move money goes to a human, who approves it before a
deterministic verifier re-checks it and executes it.

Everything runs locally with one database and no API keys (demo mode). With keys, the same code paths call
OpenAI and Gemini.

> **What is real here.** Every feature described below is implemented and covered by tests or a recorded
> evaluation run. Demo mode uses deterministic rule policies in place of LLMs and is labelled as such
> everywhere. It demonstrates the system working; it is **not** evidence of LLM reasoning quality. Measured
> results, with the run each number comes from, are in [docs/evaluations/RESULTS.md](docs/evaluations/RESULTS.md).

## Start Here for Technical Reviewers

**What it solves.** Investigating a payments incident means correlating logs, payments, ledger
entries and events, then deciding on a refund. Atlas uses agents for the legwork and keeps them away
from the parts that must be right: facts are computed by code, model claims must cite evidence, and
money moves only after a human approves and a deterministic check re-verifies.

**What has been measured, and what hasn't.** A principal-level
[audit](docs/reviews/PRINCIPAL_ENGINEERING_AUDIT.md) found 23 issues. The P0s (a refund could be
executed twice; ungrounded single-agent facts could drive actions; a clean clone could not seed) were
reproduced by failing tests and fixed. Retrieval and the classifier are measured, and the runs are
reproducible from a clean clone. **Multi-agent against single-agent with real models is not measured
yet**: the evaluation is built, budget-bounded and dry-run tested, and it needs API keys and
permission to spend about $1.30.

1. **Architecture overview:** [section 3](#3-architecture) below, then
   [docs/architecture/overview.md](docs/architecture/overview.md). The
   [reviewer guide](docs/REVIEWER_GUIDE.md) lists the files worth reading in an hour.
2. **Five-minute local walkthrough** (Docker, Python 3.13 + uv, Node 24 + pnpm; no API keys):
   ```bash
   make setup up migrate seed   # .env is created from .env.example
   make test                    # 140 tests against a real PostgreSQL; no network calls
   make api    # terminal 1, :8080      make worker   # terminal 2      make web   # terminal 3, :3000
   ```
   Verified from clean clones; see the [reproducibility report](docs/reviews/REPRODUCIBILITY_REPORT.md)
   or run `scripts/reproduce_clean_clone.sh` yourself.
3. **Example investigation:** Incidents → "Customers report being charged twice at checkout" → Start
   investigation. Or `uv run atlas investigate inc_a_duplicate_payment --variant multi_agent_rag --run`.
   The report separates facts (computed), hypotheses (cited) and recommendations (awaiting approval).
4. **Agent execution visualization:** the Workflow tab shows the graph as it runs, and the Trace tab
   shows every model call, tool call, token and cost.
   [Screenshots](docs/screenshots/) of a real run (demo mode, labelled as such):
   [workflow](docs/screenshots/investigation-workflow.jpg) ·
   [report](docs/screenshots/investigation-report.jpg) ·
   [approval](docs/screenshots/approval-pending.jpg) ·
   [duplicate refund refused](docs/screenshots/approval-refused-duplicate.jpg).
5. **RAG evaluation:** a 32-query set and a 15-query challenge set (outdated, contradictory,
   unanswerable, injection). Outdated runbooks outranked current ones in 50% of affected queries;
   status-aware ranking brought that to 0% ([ADR 0009](docs/adr/0009-status-aware-retrieval.md),
   [results](docs/evaluations/RESULTS.md)).
6. **Fine-tuning comparison:** a LoRA-tuned 0.5B model *lost* to TF-IDF + logistic regression (0.50
   vs 0.66 accuracy on unseen template families). Both are perfect on training families.
   [Why](docs/fine-tuning/EXPERIMENT_FINDINGS.md).
7. **Known limitations:** synthetic data, no live-model evaluation yet, simulated money movement, no
   authentication or roles ([section 14](#14-known-limitations),
   [assessment Q12](docs/reviews/PRINCIPAL_ENGINEERING_ASSESSMENT.md#12-what-would-prevent-this-system-from-being-deployed-to-a-real-enterprise-today)).
8. **Important ADRs:** [0007 when multi-agent is justified](docs/adr/0007-when-multi-agent-is-justified.md) ·
   [0008 deterministic verification for money](docs/adr/0008-deterministic-verification-for-money.md) ·
   [0004 retrieval vs fine-tuning](docs/adr/0004-separate-retrieval-and-fine-tuning.md) ·
   [0009 status-aware retrieval](docs/adr/0009-status-aware-retrieval.md) ·
   [0002 one PostgreSQL](docs/adr/0002-postgresql-and-pgvector.md).

Also: [engineering assessment](docs/reviews/PRINCIPAL_ENGINEERING_ASSESSMENT.md) (twelve design
questions, answered candidly) · [live evaluation plan](docs/evaluations/LIVE_MODEL_EVALUATION.md) ·
[demo script](docs/DEMO_SCRIPT.md) · [experiment records](experiments/README.md).

## Contents

1. [Project overview](#1-project-overview)
2. [Problem statement](#2-problem-statement)
3. [Architecture](#3-architecture)
4. [Technology stack](#4-technology-stack)
5. [Agent responsibilities](#5-agent-responsibilities)
6. [RAG implementation](#6-rag-implementation)
7. [Fine-tuning methodology](#7-fine-tuning-methodology)
8. [Local setup](#8-local-setup)
9. [Environment configuration](#9-environment-configuration)
10. [Running investigations](#10-running-investigations)
11. [Running evaluations](#11-running-evaluations)
12. [Testing](#12-testing)
13. [Security considerations](#13-security-considerations)
14. [Known limitations](#14-known-limitations)
15. [Future improvements](#15-future-improvements)
16. [Engineering trade-offs](#16-engineering-trade-offs)

## 1. Project overview

| Capability | Where |
|---|---|
| LangGraph supervisor + telemetry / transaction / retrieval specialists, critic and report nodes; single-agent baselines | [`packages/atlas/agents`](packages/atlas/agents) · [docs/agents](docs/agents/README.md) |
| Typed, allowlisted, read-only tools bound to one incident | [`application/tools.py`](packages/atlas/application/tools.py) |
| Deterministic analysers for payments, ledger, event ordering, telemetry (`Decimal` arithmetic) | [`domain/analysis`](packages/atlas/domain/analysis) |
| Grounding: claims must cite collected evidence; facts need observational evidence | [`domain/evidence.py`](packages/atlas/domain/evidence.py) |
| Durable execution: PostgreSQL job queue with leases, LangGraph PostgreSQL checkpoints, resume after crash | [`workers/investigation_worker`](workers/investigation_worker) |
| Model gateway: routing by task, retries with jitter, schema repair, explicit fallback, budgets, cost | [`model_gateway`](packages/atlas/model_gateway) |
| Hybrid RAG (PostgreSQL FTS + pgvector, RRF), versioned ingestion, injection screening, citations | [`retrieval`](packages/atlas/retrieval) · [docs/rag](docs/rag/README.md) |
| Fine-tuning: dataset generator with leakage controls, TF-IDF baseline, local MLX LoRA, OpenAI / Vertex adapters | [`fine_tuning`](packages/atlas/fine_tuning) · [docs/fine-tuning](docs/fine-tuning/README.md) |
| Human approval with re-verification, idempotent simulated execution, audit log | [`application/approvals.py`](packages/atlas/application/approvals.py) |
| Evaluations persisted with environment and git commit; results rendered from runs | [`evaluation`](packages/atlas/evaluation) · [methodology](docs/evaluations/methodology.md) |
| FastAPI v1 API, Next.js dashboard | [`apps/api`](apps/api) · [`apps/web`](apps/web) |

## 2. Problem statement

During a payments incident, on-call engineers correlate logs, traces, metrics, payment attempts, ledger
entries and domain events, read runbooks and past postmortems, then decide on remediation (often refunds).
LLMs can speed this up, but in this domain the failure modes are expensive. A model that miscounts a
refund, cites a log line that does not exist, or follows an instruction planted in a log message causes real
harm.

Atlas is designed around that constraint:

* **Facts are computed, not generated.** "Order 4115 was captured twice, excess 129.90" comes from an
  analyser, not from a model.
* **Every claim is traceable** to evidence IDs that tools actually returned. Unsupported claims are dropped
  and shown as rejected.
* **Autonomy is bounded structurally.** Agents cannot write anything; recommendations become approval
  requests; execution re-verifies with the same analysers.

Four synthetic scenarios exercise this: (A) duplicate payment after a timeout, where a deploy made retries
use new idempotency keys; (B) a cancelled subscription shown as active because events were applied out of
order; (C) checkout slowdown from hot-row lock contention amplified by retries; (D) a **negative control**
with provider latency and timeouts but no duplicate charge. Scenarios include prompt-injection text in a log
line and in a vendor document.

## 3. Architecture

```mermaid
flowchart LR
    UI[Next.js dashboard] -->|HTTP| API[FastAPI v1]
    CLI[atlas CLI] --> CORE
    API -->|enqueue| PG[(PostgreSQL 17 + pgvector<br/>data · queue · checkpoints · vectors · FTS)]
    W[Investigation worker<br/>lease + heartbeat] -->|claim SKIP LOCKED| PG
    W --> G[LangGraph workflow]
    G --> CORE[packages/atlas<br/>domain · application · agents · retrieval]
    CORE --> MG[Model gateway]
    MG --> P[[OpenAI · Gemini · MLX local<br/>or deterministic demo provider]]
    G -->|checkpoint every super-step| PG
```

```mermaid
flowchart LR
    intake --> plan
    plan -- parallel --> telemetry & transaction & retrieval
    telemetry & transaction & retrieval --> consolidate
    consolidate -- more evidence --> plan
    consolidate --> validate --> report
```

A modular monolith: one Python codebase, three processes (API, worker, web), one datastore. Layering
(domain ← application ← agents/retrieval/gateway ← infrastructure/composition roots) is enforced in CI by
import-linter. Details: [docs/architecture/overview.md](docs/architecture/overview.md) and the
[ADRs](docs/adr/README.md).

## 4. Technology stack

| Area | Choice (version checked Dec 2026) |
|---|---|
| Backend | Python 3.13, FastAPI 0.165, Pydantic 2.14, SQLAlchemy 2.1, Alembic 1.20, psycopg 3.3 |
| Orchestration | LangGraph 1.2 + `langgraph-checkpoint-postgres` 3.2 |
| Data | PostgreSQL 17 + pgvector 0.8 (HNSW), PostgreSQL full-text search |
| Models | OpenAI SDK 3.x (gpt-5-mini, text-embedding-3-small), google-genai 3.x (gemini-2.5-flash, gemini-embedding-001), mlx-lm 0.32 (local) |
| ML | scikit-learn 1.9 (baseline), MLX LoRA (Qwen2.5-0.5B-Instruct 4-bit) |
| Observability | structlog (JSON, redaction), OpenTelemetry (OTLP; works with Jaeger/Tempo/Langfuse) |
| Frontend | Next.js 16 (App Router), React 19, TypeScript strict, Tailwind 4, shadcn/ui, TanStack Query, React Flow, Recharts |
| Tooling | uv, pnpm, Ruff, mypy `--strict`, import-linter, pytest, ESLint, Docker Compose, GitHub Actions |

## 5. Agent responsibilities

| Agent | Does | Tools |
|---|---|---|
| Supervisor (`intake`, `plan`, `consolidate`) | Loads the incident, optionally classifies it, plans which specialists run and what to retrieve, merges findings into ranked hypotheses, decides whether one more round is needed | `get_incident_overview` |
| Telemetry | Logs, spans, metrics → timeouts, retries, retry storms, latency spikes, lock waits, pool saturation; timeline | `search_logs`, `get_trace_spans`, `get_metrics` |
| Transaction | Payments, ledger, events, snapshots → duplicate captures, idempotency-key reuse, ledger balance/overcharge, invalid transitions, out-of-order processing, state divergence | `get_payment_attempts`, `get_ledger_entries`, `get_domain_events`, `get_state_snapshots` |
| Retrieval | Hybrid search over runbooks, API contracts, architecture notes, postmortems, policies | `search_documents` |
| Risk / validation | Grounding of every claim; independent critique (different model family when live) that can downgrade or reject | none |
| Report | Remediation actions built **in code** from analyser output; narrative by the model; citations and provenance | none |

Agents exchange typed contracts (`AgentTask`, `AgentResult`, `*Output` schemas), never free text.
More: [docs/agents](docs/agents/README.md).

## 6. RAG implementation

Structure-aware chunking (headings, then paragraphs, with overlap), versioned and checksum-idempotent
ingestion, PostgreSQL FTS (section titles weighted) and pgvector HNSW fused with reciprocal rank fusion,
metadata filters, explainable results (lexical rank, vector rank, matched terms), injection screening with
stored flags and prompt-time neutralisation, and chunk-level citations. Superseded documents (front matter
`status: superseded`) rank after current ones and are labelled in evidence and prompts. The production
configuration (RRF with status-aware ordering, no reranker) was chosen from the retrieval evaluation,
including a challenge set of outdated and contradictory documents ([ADR 0009](docs/adr/0009-status-aware-retrieval.md)).
[docs/rag](docs/rag/README.md).

## 7. Fine-tuning methodology

Fine-tuning is used for one narrow task, incident classification. It is never used for knowledge, which
comes from RAG ([ADR 0004](docs/adr/0004-separate-retrieval-and-fine-tuning.md)).

1. **Dataset** (`atlas ft-dataset`): 1,097 synthetic examples from 40 template families. The split is by
   family, so test phrasings never appear in training. The dataset includes ambiguous, misleading,
   partial and out-of-scope examples. Validation rejects cross-split near-duplicates, cross-split
   families, similarity to the evaluation scenarios, and PII-like text.
2. **Baselines:** TF-IDF + logistic regression; a base model zero-shot and few-shot.
3. **Fine-tuning:**
   * **Local:** LoRA on Qwen2.5-0.5B-Instruct (4-bit) with MLX. Free and runs in a few minutes on Apple
     Silicon. The checkpoint is selected by validation loss.
   * **Cloud:** OpenAI and Vertex AI adapters. They are paid and opt-in, and have not been run in this
     repository.
4. **Comparison** on the held-out test split: accuracy, macro and per-class F1, confusion matrix, valid
   output rate, severity and abstention accuracy, per-difficulty accuracy, latency, tokens and cost.
5. **Integration:** the classifier sits behind the `IncidentClassifier` port. A report always names the
   backend that actually ran (`llm-finetuned`, `tfidf`, …), with fallback when one is unavailable.

**Measured (local run, held-out families):** LoRA lifted the 0.5B model from 0.154 macro F1 zero-shot
and 0.303 few-shot to 0.434, with 100% valid JSON. TF-IDF + logistic regression scored 0.637 and stays
the default classifier. Errors fall in whole template families, so the effective test size is 8
families. The result holds on the validation families (0.35 vs 0.67 accuracy), and both models are perfect
on training families: LoRA memorised template wording. [EXPERIMENT_FINDINGS](docs/fine-tuning/EXPERIMENT_FINDINGS.md)
has the analysis.

Results: [RESULTS.md](docs/evaluations/RESULTS.md#incident-classifier) · details:
[docs/fine-tuning](docs/fine-tuning/README.md).

## 8. Local setup

Requirements: Docker (or Colima), Python 3.13 with [uv](https://docs.astral.sh/uv/), Node 24 with pnpm.
Ports: PostgreSQL **5442**, API **8080**, dashboard **3000**.

```bash
make setup          # uv sync + pnpm install + .env from .env.example
make up             # PostgreSQL 17 + pgvector
make migrate        # schema + LangGraph checkpoint tables
make seed           # synthetic incidents, document ingestion, classifier dataset + TF-IDF baseline

make api            # terminal 1: http://localhost:8080/docs
make worker         # terminal 2
make web            # terminal 3: http://localhost:3000
```

Optional local LLM classifier (Apple Silicon, downloads ~280 MB once): `make ft-train-local`.

## 9. Environment configuration

See [`.env.example`](.env.example). The important variables:

| Variable | Default | Meaning |
|---|---|---|
| `ATLAS_MODE` | `demo` | `demo` = deterministic policies, no keys, no cost; `live` = real model calls |
| `OPENAI_API_KEY`, `GEMINI_API_KEY` | empty | Live providers; the routing table is in [`config/model_routing.json`](config/model_routing.json) |
| `ATLAS_EMBEDDING_MODEL` | `local:hash-768` | Or `openai:text-embedding-3-small` / `gemini:gemini-embedding-001` (re-ingest after changing) |
| `ATLAS_CLASSIFIER_BACKEND` | `tfidf` | `tfidf`, `llm-base`, `llm-finetuned`, `none` |
| `ATLAS_MAX_MODEL_CALLS` / `_TOTAL_TOKENS` / `_COST_USD` / `_WALL_SECONDS` | 40 / 200k / 1.00 / 600 | Per-investigation budget; API callers can only tighten it |
| `ATLAS_API_TOKEN` | unset | When set, every POST requires `Authorization: Bearer …` |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | unset | Export OpenTelemetry traces ([observability](docs/operations/observability.md)) |

Prices used for cost estimates are in [`config/model_pricing.json`](config/model_pricing.json), each with
its date and source. A model without a price reports **unknown** cost, never zero.

## 10. Running investigations

From the dashboard: **Incidents → pick one → Start investigation**, choose a variant, and watch the graph,
timeline and trace update. The report tab separates facts, hypotheses and recommendations. Approvals need a
named approver, then a separate execute step.

From the CLI or API:

```bash
uv run atlas investigate inc_a_duplicate_payment --variant multi_agent_rag --run

curl -s -X POST localhost:8080/api/v1/investigations \
  -H 'content-type: application/json' \
  -d '{"incident_id":"inc_a_duplicate_payment","variant":"multi_agent_rag_classifier"}'
```

Variants: `multi_agent_rag_classifier`, `multi_agent_rag`, `multi_agent_no_validation`, `single_agent_rag`,
`single_agent`. Single-agent variants need `ATLAS_MODE=live`.

## 11. Running evaluations

```bash
make evaluate                       # retrieval + investigation variants (demo) + TF-IDF classifier: free
make evaluate-live-plan             # free dry run of the live evaluation: calls, tokens, cost; no network
make ft-eval-local                  # TF-IDF vs local base zero/few-shot vs LoRA: free, local
uv run atlas eval-report            # regenerate docs/evaluations/RESULTS.md from persisted runs

# Paid, opt-in (each prints an estimate and requires --confirm-cost):
make evaluate-live                  # all investigation variants with live models, 3 repeats, bounded by
                                    # evaluation-wide request/token/cost ceilings (default $3.00)
make eval-classifier-live           # API zero-shot / few-shot / fine-tuned classifiers
```

Methodology, metrics and caveats: [docs/evaluations/methodology.md](docs/evaluations/methodology.md).
The evaluation dashboard (`/evaluations`) shows only runs that were actually executed.

## 12. Testing

```bash
make lint typecheck     # ruff, import contracts, mypy --strict, eslint, tsc
make test-unit          # unit + contract tests (no database, no network)
make test-integration   # PostgreSQL-backed integration + end-to-end API tests (needs `make up`)
make test-live          # PAID: small live-provider checks, only with ATLAS_LIVE_TESTS=1
```

What the tests cover, beyond happy paths: provider timeouts and retries, invalid model output (repair, then
degrade to facts only), fabricated citations, critic rejections, missing evidence, retrieval outage, budget
exhaustion, cancellation, a worker crash mid-investigation resumed from the PostgreSQL checkpoint without
re-running completed nodes, lost checkpoints, lease expiry, prompt injection, tool permission and argument
violations, approval state rules, re-verification and idempotent execution, dataset leakage detection, and a
contract test that runtime code never reads evaluation answers. No test calls a paid API unless you opt in.

## 13. Security considerations

Defence in depth, documented in the [threat model](docs/security/threat-model.md):

* **Least privilege:** read-only, typed, allowlisted tools bound to one incident. No SQL, shell or URL tools.
* **Untrusted input:** documents, logs and model output are data. Injection screening is a tripwire; the
  boundary is structural (no write tools, grounding, deterministic actions, human approval).
* **Money:** amounts and targets are computed by analysers, re-verified at execution, idempotent, audited.
* **Secrets:** keys come only from the environment as `SecretStr`, are never logged or returned, and pass
  through log redaction. Prompt and completion text are not logged.
* **Limits:** per-investigation budgets, tool-call budgets, statement timeouts, bounded loops.
* **Not production-ready:** no user authentication or RBAC (the approver name is free text), single-tenant,
  and the dashboard is unauthenticated. See the threat model's "before any production use" list.

## 14. Known limitations

* **Synthetic data.** Four scenarios, 15 documents (2 superseded), 32 labelled retrieval queries plus 15
  challenge queries, a synthetic classifier dataset. Numbers measure this system on this data; they do not predict production accuracy.
* **Demo mode is not LLM evidence.** Demo investigation scores reflect rule policies written alongside the
  scenarios. Live multi-agent and single-agent comparisons require `make evaluate-live` (paid). Whether
  multi-agent beats the single-agent baseline here is therefore **not yet measured**.
* **Cloud fine-tuning has not been run.** The OpenAI and Vertex adapters are implemented but blocked on
  credentials and an eligible account. OpenAI fine-tuning is closed to new organisations, and Vertex
  requires a GCP project. Inference against a Vertex-tuned endpoint is not wired into the gateway.
* **The fine-tuned local classifier loses to TF-IDF** on this dataset, and the test set has one
  unseen template family per category, so per-class results are coarse.
* **Local embeddings are lexical.** `local:hash-768` is a hashing embedder, so "vector" results in demo mode
  are a floor.
* **The analysers encode assumptions** (one provider reference per real capture, version-ordered events);
  variants they do not model are missed rather than misreported.
* **Apple M5 / macOS 26.0:** MLX's neural-accelerator kernels fail to compile on this OS build. Atlas
  detects this and falls back to the previous GPU kernel family, which works but is slower
  ([details](docs/fine-tuning/README.md#known-issue-mlx-on-m5--macos-260)).
* **Operations:** no checkpoint retention job, no API pagination on trace events, polling rather than
  streaming in the UI. A corrupted checkpoint fails the investigation visibly but needs manual recovery.
* **Retrieval:** both sides of a contradiction reach the agent's context only half the time; there is no
  diversity-aware selection.
* **Simulated execution is at most once per target**, not exactly-once against a real provider; there
  is no real provider.

## 15. Future improvements

* Run the live evaluation matrix (3 repeats × 5 variants × 4 scenarios) and decide whether multi-agent earns
  its cost ([ADR 0007](docs/adr/0007-when-multi-agent-is-justified.md)).
* More scenarios, including adversarial ones (contradictory evidence, partial telemetry), and
  human-labelled reports for calibration.
* Cross-encoder reranker evaluated against the same retrieval set; semantic embeddings in CI with a cached
  embedding fixture.
* Authentication (OIDC), approver roles and four-eyes approval above a threshold, row-level security for
  tenants.
* Server-sent events for live traces, and a retention policy for checkpoints and traces.
* Calibrated confidence: compare stated hypothesis confidence with outcome frequency across live runs.

## 16. Engineering trade-offs

The central ones (full reasoning in [docs/PRINCIPAL_ENGINEERING_NOTES.md](docs/PRINCIPAL_ENGINEERING_NOTES.md)
and the [ADRs](docs/adr/README.md)):

* **Determinism over fluency for money.** Analysers and verifiers are less flexible than a model, but they
  are exact, testable and auditable.
* **PostgreSQL for everything.** One system to run and transactional consistency across queue, state and
  evidence, at the cost of peak vector-search scale and a lower-latency broker.
* **Explicit graph over agent autonomy.** Control flow lives in code; the model decides content, not
  routing. Less "agentic", much easier to bound, test and resume.
* **Multi-agent is a hypothesis, not a premise.** The single-agent baseline is in the evaluation matrix
  so the cost of orchestration has to be justified by measurements.
* **Small, honest evaluations over large, unverifiable ones.** Every number is tied to a run ID, a commit
  and a mode, and demo results carry their caveat.

## License

[Apache-2.0](LICENSE). Contributions: [CONTRIBUTING.md](CONTRIBUTING.md).
