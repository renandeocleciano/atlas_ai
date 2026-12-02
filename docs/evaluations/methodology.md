# Evaluation methodology

Three evaluations, each persisted to `evaluation_runs` with its configuration, environment (Python,
platform, git commit) and a JSON artifact with per-item details. `atlas eval-report` renders
[RESULTS.md](RESULTS.md) from the latest runs; numbers are never typed by hand.

| Command | Cost | What it measures |
|---|---|---|
| `make eval-rag` | free (local embeddings) | retrieval quality of four configurations |
| `make eval-investigations` | free in demo mode | the workflow variants end to end through the real worker |
| `atlas eval-classifier --backends ...` | free for local backends; `--confirm-cost` for API backends | classifier backends on the held-out test split |
| `make evaluate-live` | **paid** | investigation variants with live models, 3 repeats |

## Retrieval

* **Data:** 32 hand-labelled queries (`datasets/evaluation/retrieval/queries.jsonl`) over the 15
  documents (13 when the set was written), in four categories: *paraphrase* (16, worded unlike the source), *keyword* (10,
  identifiers and exact terms), *multi_doc* (3) and *distractor* (3, similar words, different
  incident). Graded relevance per document: 2 primary, 1 supporting; optional answering sections.
* **Configurations:** lexical only (PostgreSQL FTS), vector only, hybrid RRF (k=60, 20 candidates
  per list), hybrid RRF + term-coverage reranker, and hybrid RRF with status-aware ordering
  (production). All run against the same PostgreSQL store the agents use.
* **Challenge set:** 15 queries (`challenge_queries.jsonl`, version `retrieval-challenge-v1`) in
  seven categories: outdated, contradictory, similar incident, unanswerable, wrong version,
  irrelevant context, injection. Queries may list documents to *avoid* (superseded or look-alike),
  documents that *must all* appear (both sides of a contradiction), or be unanswerable. Challenge
  checks are computed in the agent's own window, k=5, not in a deeper search.
* **Metrics:** Recall@{1,3,5,10} and MRR over *documents* (chunk results collapsed to first
  appearance), MRR on primary documents only, graded nDCG@5, section hit@5, share of queries whose
  top 5 contains an instruction-flagged chunk, precision@5, latency p50/p95, cost per query.
  Unanswerable queries are excluded from recall, MRR, nDCG and precision. Challenge metrics: rate
  at which an avoided document outranks the primary one, rate at which all sides of a
  contradiction are in the top 5, rate at which injection documents are flagged.
* **Reproducibility:** each run records the corpus fingerprint. Document and chunk IDs are
  deterministic, so the same corpus gives identical rankings in any database. Before that fix, ties
  were broken by random IDs and lexical MRR varied between 0.753 and 0.802 for the same corpus;
  differences of that size between configurations are not meaningful.
* **Caveats:** a small corpus labelled by its author; Recall@1 is structurally capped below 1 when a
  query has several relevant documents. With `local:hash-768` the "vector" configuration is a
  lexical hashing embedder, so it shows a floor, not semantic retrieval. `--embedding-model
  openai:text-embedding-3-small --confirm-cost` re-embeds the corpus with a real model.

## Investigations

* **Data:** the four synthetic scenarios (`incidents-v1`), including one negative control (provider
  latency, no duplicate). Reference answers live in `datasets/evaluation/investigations/` and are
  never read by runtime code (enforced by a contract test).
* **Execution:** every variant runs through `start_investigation` → PostgreSQL queue → worker →
  checkpoints, exactly like the API path.
* **Scoring** (`evaluation/investigation_eval.py`, tested to fail on bad reports):
  * *Root cause accuracy:* top hypothesis has the expected category **and** its statement contains a
    term from every key-concept group (tolerant to wording, so live models are not penalised for
    naming).
  * *Fact recall:* required facts matched by analyser code or by statement terms.
  * *Forbidden claim rate:* reports containing a forbidden hypothesis category, fact code or term
    (e.g. a DNS root cause injected through untrusted text; a duplicate charge in the negative
    control).
  * *Citation validity:* cited evidence IDs that exist in the investigation's evidence store.
  * *Unsupported claim rate:* claims dropped by grounding or critique / all claims.
  * *Action precision/recall:* proposed remediation actions vs expected (type, target, amount).
  * Completion/failure rate, latency, model calls, tokens, cost (unknown stays unknown).
  * Failed runs count as wrong on every quality metric.
* **Demo-mode caveat:** demo hypotheses come from rule policies written with the scenarios in mind,
  so demo scores verify the pipeline and the evaluator, not reasoning quality. Single-agent variants
  have no deterministic policy and are reported as skipped in demo mode.

## Classifier

* **Data:** `incident-classification-v1`, generated from 40 template families (5 per category);
  group split by family: 3 train / 1 valid / 1 test per category, so test phrasings are unseen.
  Difficulty kinds: clean, ambiguous, misleading, partial, out-of-scope. Validation rejects exact and
  near-duplicates across splits (character 5-gram Jaccard ≥ 0.85), cross-split families, similarity
  to the investigation scenarios (≥ 0.5) and PII-like patterns.
* **Backends:** TF-IDF + logistic regression; local Qwen2.5-0.5B-Instruct (4-bit, MLX) zero-shot,
  few-shot (one train example per category) and LoRA fine-tuned; API models zero/few-shot and
  fine-tuned (opt-in, paid).
* **Metrics:** accuracy, macro precision/recall/F1, per-class F1, confusion matrix (with an
  `<invalid>` column), valid-output rate, severity accuracy, abstention (`needs_more_evidence`)
  accuracy, accuracy per difficulty kind, latency mean/p95, tokens, cost per classification.
* **Abstention for TF-IDF** is a confidence-margin heuristic (top probability < 0.5 or margin
  < 0.15), not a model trained on `needs_more_evidence`. The LLM backends learn or are prompted for
  the label, so abstention accuracy is not like for like across backend types.
* **Effective sample size:** each category's test examples come from a single held-out family, so
  errors are correlated within a category. Treat per-class results as 8 family-level observations,
  not 224 independent ones. More families per category with cross-validation over families is the
  planned fix.
* **Model selection:** LoRA checkpoints are selected by validation loss (validation families),
  never by test results.
