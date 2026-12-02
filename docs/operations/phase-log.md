# Phase log

The record of each implementation phase: what was verified, and what was not. "Verified" means a
command was run and its output was checked. Commit hashes in phases 0–4 are from before the history rewrite that removed co-author trailers; [experiments/README.md](../../experiments/README.md) maps them to current hashes. The history up to `36c3efb` is on GitHub; later commits are local.

| Phase | Commit | Verified | Not verified / deferred |
|---|---|---|---|
| 0–1 Foundation: domain, analysers, tools, gateway, LangGraph workflow, API, worker | `43d8a67` | ruff, mypy `--strict`, import contracts; demo investigations for all four scenarios end to end | Live provider calls |
| 2 Tests, Dockerfile, CI | `5cff4e6` | 108 tests passing: unit, contract, integration (PostgreSQL), e2e; failure injection (timeouts, invalid output, crash resume, lease expiry, injection, budgets) | The CI workflow file has not run on GitHub (not pushed) |
| 3 Evaluation | `640264b` | Retrieval evaluation (4 configs, 32 queries) and investigation evaluation (demo) persisted with run IDs | Live investigation matrix (paid; needs approval) |
| 3b Dashboard | `ca39bcb` | `pnpm lint`, `tsc`, `next build` (re-run in phase 6) | Document upload UI, audit viewer, SSE (not implemented) |
| 4 Fine-tuning, ADRs, threat model | `7d9114f` | Dataset generation and validation; TF-IDF baseline; local MLX LoRA training (205 s on M5, best val loss 0.891 at iteration 200); classifier comparison run (see RESULTS.md) | OpenAI / Vertex tuning jobs (paid; not submitted) |
| 5–6 Docs: README, observability, agents, RAG, fine-tuning, methodology, engineering notes | `36c3efb` | Every doc claim checked against code; relative links checked; results rendered from runs by `atlas eval-report` | Screenshots (none committed; none generated) |
| 7 Principal engineering review | `198d889` … `b252ceb` and the docs commit after it | 23 findings ([audit](../reviews/PRINCIPAL_ENGINEERING_AUDIT.md)); every fixed finding has a regression test that failed first; 140 tests pass; four clean-clone runs ([report](../reviews/REPRODUCIBILITY_REPORT.md)); dashboard checked in Chrome with real screenshots; classifier diagnostics on validation and training splits; live-evaluation dry run | Live model evaluation (no API keys; paid); CI on GitHub after the fixes (not pushed) |

## Environment of the verified runs

Apple M5, 16 GB, macOS 26.0 (25A8353); Python 3.13 (uv); PostgreSQL 17 + pgvector in Colima; Node 24.
MLX ran with the automatic `MLX_METAL_GPU_ARCH=applegpu_g16s` override
([why](../fine-tuning/README.md#known-issue-mlx-on-m5--macos-260)).
