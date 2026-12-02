# Implementation Plan

Each phase ends with a validation gate. A phase is "done" only when its gate passes on a clean
checkout; the result (pass/fail) is recorded in [`docs/operations/phase-log.md`](operations/phase-log.md).

| Phase | Scope | Validation gate |
|---|---|---|
| 0 | Architecture, data model, workflow design, risks | This document + `docs/architecture/overview.md` reviewed |
| 1 | Monorepo, uv/pnpm, Docker Compose (pgvector/pg17), Alembic, health endpoints, synthetic incidents + seed, CI | `make up migrate seed` works; `make lint typecheck test` green |
| 2 | Domain analysers, typed tools, model gateway (deterministic + OpenAI + Gemini), LangGraph workflow, PostgreSQL checkpoints, worker with leases, investigation API | An investigation runs end-to-end through API + worker in demo mode; e2e test green |
| 3 | Ingestion (md/txt/json/pdf), chunking, embeddings, FTS + pgvector hybrid with RRF, reranker seam, citations, injection handling, retrieval evaluation | Retrieval eval produces a persisted artifact; retrieval agent cites chunks |
| 4 | Fine-tuning dataset generator + validation, local MLX LoRA training, OpenAI + Vertex adapters (opt-in), job tracking, model registry, classifier evaluation (TF-IDF baseline, zero-shot, few-shot, fine-tuned) | Local LoRA run produces a registered adapter and a measured eval artifact |
| 5 | Failure recovery tests, budgets, cancellation, approvals, redaction, audit log, OpenTelemetry | Failure-injection suite green |
| 6 | Dashboard (overview, explorer, workspace, evidence, report, evaluations, traces), README, ADRs, notes | UI shows real persisted runs; docs match code |

## Key risks

| Risk | Mitigation |
|---|---|
| Demo mode is mistaken for proof of LLM quality | Provider/model stamped on every output; demo results labelled `deterministic`; README states it |
| Multi-agent adds cost without quality | Evaluation harness compares single-agent vs multi-agent on identical scenarios; result reported whatever it is |
| LLM fabricates evidence | Evidence registry + grounding validator; findings citing unknown IDs are rejected and counted |
| Duplicate side effects on resume | Workflow is read-only; only approved simulated actions mutate, guarded by idempotency keys |
| OpenAI fine-tuning closed to new orgs; Gemini API has no tunable model | Primary path is local LoRA (MLX); OpenAI + Vertex adapters implemented, opt-in, blocked step documented |
| Provider SDK drift | Providers isolated behind one adapter each; contract tests with fakes; live suite opt-in |
| Synthetic data leaks answers into prompts | Reference answers live only in `datasets/evaluation/`; a test asserts no prompt template references them |
