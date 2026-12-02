# Experiments

Machine-readable records of every evaluation run cited in the documentation, committed so results
survive a fresh clone. Each record is the JSON that `save_run` wrote: run ID, kind, mode, dataset
version, configuration (including environment, git commit, corpus fingerprint or prompt version
where applicable), metrics and per-item details.

| Directory | Contents |
|---|---|
| `rag/results/` | Retrieval runs: `retrieval-v1` (32 queries) and `retrieval-challenge-v1` (15 queries) |
| `multi_agent/results/` | Investigation-variant runs. Demo-mode runs carry a caveat; live runs are written here by `make evaluate-live` |
| `multi_agent/plans/` | Dry-run plans for the live evaluation (`make evaluate-live-plan`): estimates, never measurements |
| `fine_tuning/results/` | Classifier comparisons (test split) and diagnostics (valid split, train sample) |
| `fine_tuning/training/` | LoRA training metadata, adapter config and the ANSI-stripped training log per run. Adapter weights are not committed |
| `fine_tuning/registry_snapshot.json` | Model registry at the time of the fine-tuning audit, including the superseded first run |

Nothing here is edited by hand. `docs/evaluations/RESULTS.md` is rendered from the database rows
these files mirror (`uv run atlas eval-report`).

## Commit hashes in older records

The repository history was rewritten once, before the first push, to remove co-author trailers.
The trees are identical; only the hashes changed. Records created before that point cite the old
hashes:

| Recorded hash | Current hash | Commit |
|---|---|---|
| `43d8a67` | `efe0961` | backend foundation |
| `5cff4e6` | `77b5bb3` | tests, Dockerfile, CI |
| `640264b` | `008fdee` | evaluation framework |
| `ca39bcb` | `2e95b44` | web dashboard |
| `7d9114f` | `b463a22` | fine-tuning pipeline |
| `755466b` | `36c3efb` | documentation |

## Comparability

* Retrieval numbers are comparable only between runs with the same `corpus_fingerprint`. Runs from
  before the fingerprint was recorded used the 13-document corpus; the challenge set added two
  superseded documents (15 documents).
* Retrieval runs before commit `b252ceb` used random chunk IDs, which decide ranking ties; their
  numbers depend on the database they ran in. Runs from `b252ceb` on (`eval_rag_8f57e572…`,
  `eval_rag_63522b2e…`) are reproducible: a clean clone gives identical metrics. The earlier runs are
  kept as a record, not as the reference.
* Dry-run plans depend on prompt version and retrieval results. `plan-20261202T042114.json` is the
  reproducible one; the earlier plan used an older prompt version.
* The first classifier run (`eval_classifier_f9b4…`) is TF-IDF only; the four-backend comparison is
  `eval_classifier_a2fd…`.
