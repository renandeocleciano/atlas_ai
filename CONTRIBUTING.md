# Contributing

## Setup

```bash
make setup        # uv sync, pnpm install, creates .env from .env.example
make up migrate   # PostgreSQL 17 + pgvector on localhost:5442, schema + checkpoint tables
make seed         # synthetic incidents, document ingestion, classifier dataset + TF-IDF baseline
```

## Before opening a pull request

```bash
make lint         # ruff, ruff format --check, import-linter contracts, eslint
make typecheck    # mypy --strict, tsc
make test         # unit + contract + integration + e2e (needs `make up migrate`)
make evaluate     # deterministic evaluations (free)
```

CI runs the same commands against a pgvector service container.

## Ground rules

* **Layering is enforced.** `atlas.domain` imports nothing from other layers or frameworks; only
  composition roots (`bootstrap`, CLIs, API, worker, evaluation) import `atlas.infrastructure`. If
  `lint-imports` fails, fix the dependency rather than the contract.
* **New agent capabilities are tools**, with a strict Pydantic argument model, a read-only
  implementation bound to the incident, and an explicit entry in `AGENT_PERMISSIONS`. No SQL, shell
  or URL tools.
* **Money is computed by code.** Anything that produces an amount or a target for an action goes in a
  deterministic analyser with `Decimal` arithmetic and a verifier used at execution time.
* **Model outputs are schemas** (`extra="forbid"`), validated by the gateway.
* **Tests do not call paid APIs.** Use the deterministic provider or `ScriptedProvider`. Live tests
  are marked `@pytest.mark.live` and run only with `make test-live`.
* **Numbers in docs come from runs.** Regenerate `docs/evaluations/RESULTS.md` with
  `atlas eval-report`; never edit measured values by hand. Do not describe a feature as working
  until a test or a recorded run shows it.
* **Never commit** `.env`, keys, model weights (`artifacts/models/`), or real customer data.
* English for code, comments, docs, commit messages and UI text. Conventional commit prefixes
  (`feat:`, `fix:`, `test:`, `docs:`, `refactor:`).

## Paid operations

`make evaluate-live`, `make eval-classifier-live`, `make ft-submit-openai` and `make ft-submit-vertex`
spend money. Each requires `--confirm-cost`, prints an estimate first, and is never part of setup or
CI.
