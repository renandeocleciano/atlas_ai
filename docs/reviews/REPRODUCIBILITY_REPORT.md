# Reproducibility report

**Result: the documented setup works from a clean clone, after two fixes this report led to.** The
first clean-clone run failed at `make seed`, a P0. A later run exposed non-deterministic retrieval
results. Both are fixed, and the final run passed every step with metrics identical to the
development database.

Anyone can repeat this with [`scripts/reproduce_clean_clone.sh`](../../scripts/reproduce_clean_clone.sh).
It clones into a new directory and uses its own Docker Compose project and ports (DB 5446, API 8096,
web 3096), so nothing from an existing checkout, database or cache is reused. It follows the
documented path, `.env` from `.env.example` with only the database port changed, and uses no API
keys. It removes its database volume at the end.

## Environment

Apple M5, macOS 26.0, Docker via Colima, Python 3.13 (uv), Node 24, pnpm 10.27.0, 2026-12-02. The
repository was cloned from the local checkout, so unpushed commits could be tested. The GitHub copy
lags behind and was not re-tested after the fixes; nothing has been pushed during this review.

## Runs

Step results are exit codes; durations in seconds, with package caches warm.

| Step | Run 1 · `5ec2516` | Run 2 · `8f976c0` | Run 3 · `b252ceb` | Run 4 · `b252ceb`, repository script |
|---|---|---|---|---|
| clone, `.env` from example | ok | ok | ok | ok |
| `make setup` | ok (4) | ok (3) | ok (4) | ok (4) |
| `make up` | ok (2) | ok (2) | ok (1) | ok (1) |
| `make migrate` | ok (6) | ok (4) | ok (5) | ok (6) |
| `make seed` | **FAIL** | ok (20) | ok (16) | ok (19) |
| `make test` | ok (31) | ok: 113 + 26 passed | ok: 113 + 27 passed | ok: 113 + 27 passed |
| `make lint`, `make typecheck` | ok | ok | ok | ok |
| `make evaluate` | **FAIL** | ok (6) | ok (6) | ok (6) |
| `make evaluate-live-plan` | ok | ok: 318 calls, $1.3393 | ok: 300 calls, $1.2832 | ok |
| API `/health` | script error* | ok | ok | ok |
| Demo investigation via API | **FAIL**: stuck `running` | ok | ok | ok |
| `pnpm build` (production) | ok | ok | ok | ok |
| Six dashboard routes return 200 | ok | ok | ok | ok |
| `docker compose down -v` | ok | ok | ok | ok |

\* Run 1 called `/api/v1/health`; the endpoint is `/health`. That was a mistake in the script, not in
the repository; it was fixed before run 2.

Demo investigation (runs 2–4): `inc_a_duplicate_payment` with `multi_agent_rag` completed in about 2 s
through `POST /api/v1/investigations` and a separate worker process. Top hypothesis
`RETRY_WITHOUT_IDEMPOTENCY_KEY`, 29 confirmed facts, 43 citations.

### Run 1: what failed and why (F-03)

`make setup` copies `.env.example`, which has `OPENAI_API_KEY=` and `GEMINI_API_KEY=` with no value.
Settings read them as empty secrets instead of "not configured". The gateway therefore built an
OpenAI client with an empty key, and the SDK raised `OpenAIError: Missing credentials`. `make seed`
and `make evaluate` crashed. The API accepted the investigation, but the worker crashed when it
claimed the job, so the investigation stayed `running`. The development machine never hit this
because it had no `.env`, and neither did CI.

Fix (`8f976c0`): blank secrets mean unset; regression test `tests/unit/test_settings.py`. CI now
copies `.env.example` before running, as the documented setup does.

### Runs 2 and 3: results that depended on the database (F-23)

Run 2 passed every step, but its numbers differed from the development database at the same code:

| | Development DB | Clean clone, run 2 |
|---|---|---|
| retrieval-v1 lexical MRR | 0.766 | 0.802 |
| retrieval-v1 hybrid_rrf MRR | 0.849 | 0.870 |
| dry-run plan | 300 calls, $1.2832 | 318 calls, $1.3393 |

Same corpus fingerprint (`31bf821a9ca8ee69`, 15 documents), so the difference was not the data.
Ranking ties are broken by chunk ID, and chunk IDs were random UUIDs created at ingestion. Different
IDs led to different tie-breaks, different retrieved evidence and, in the dry run, different numbers
of supervisor rounds.

Fix (`b252ceb`): deterministic document and chunk IDs; regression test
`test_ingestion_ids_are_deterministic_so_rankings_reproduce`. The development database was
re-ingested. Run 3 then matched it exactly:

| | Development DB (re-ingested) | Clean clone, run 3 |
|---|---|---|
| retrieval-v1 MRR: lexical / vector / hybrid / rerank / status | 0.753 / 0.846 / 0.854 / 0.927 / 0.860 | 0.753 / 0.846 / 0.854 / 0.927 / 0.860 |
| TF-IDF classifier, test split | 0.661 accuracy | 0.661 accuracy |
| dry-run plan (prompt `98096edd1968`) | 300 calls, $1.2832 | 300 calls, $1.2832 |

## Browser check of the dashboard

The script's route check only shows that Next.js serves each page. The pages fetch data in the
browser, and the API's CORS allowlist is `localhost:3000`, so the script's isolated web port cannot
load data from a browser. The data path was therefore checked separately in Chrome, on the
documented ports (API 8080, production web build on 3000) against the development database at
`b252ceb`:

* `/incidents` lists the four incidents with their investigation counts.
* A new investigation shows the workflow graph (`intake → plan → telemetry, transaction, retrieval →
  consolidate → validate → report`), the report and pending approvals.
* Approving and executing the refund for `ord_4115`, then approving the same refund in a second
  investigation of the same incident: the second execution shows **Execution refused**, "the same
  operation was already executed by approval apr_ce47…". This is the F-01 fix working end to end
  through the UI and API.

Screenshots of that session are in [`docs/screenshots/`](../screenshots/). They are real captures,
and every page is labelled "demo mode".

## What was not verified

* **The GitHub copy.** Clean clones were taken from the local repository. Until the commits are
  pushed and CI runs, the GitHub repository still has the F-03 and F-04 bugs.
* **Linux and Intel.** Only Apple Silicon macOS was tested. CI runs the Python and web jobs on Ubuntu.
  The MLX fine-tuning path is Apple-only by design and is not part of the setup.
* **A cold dependency cache.** `uv` and `pnpm` caches were warm; a first install downloads several
  hundred MB and takes minutes, not seconds.
* **`make dev`-style hot reload** (`make api`, `make web` with `--reload` and `next dev`). The check
  used a production build.
* **Live mode.** No API keys were available. `make evaluate-live` stops at its credentials preflight,
  which is the intended behaviour.
