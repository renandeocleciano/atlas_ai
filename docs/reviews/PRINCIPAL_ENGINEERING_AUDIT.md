# Principal engineering audit

Scope: the whole repository at `36c3efb`, the version first pushed, reviewed as a skeptical principal
engineer would before production. Fixes are in the commits that follow it.

**How to read this.** Each finding is labelled:

* **Verified**: reproduced by a failing test, a command, or a measurement, with the evidence named.
  All verified findings marked *fixed* have a regression test that failed before the fix.
* **Hypothesis**: a credible risk from reading the code or design, not demonstrated here.

Priority: **P0**, wrong or unsafe result, or the documented path does not work. **P1**, a correctness
or trust gap a reviewer would reasonably flag. **P2**, quality, clarity or future risk.

## Summary

| ID | Pri | Subsystem | Finding | Kind | State |
|---|---|---|---|---|---|
| F-01 | P0 | Approvals | Same refund could execute twice across re-investigations | Verified | Fixed |
| F-02 | P0 | Agents | Single-agent facts skipped grounding and could drive actions or crash the report | Verified | Fixed |
| F-03 | P0 | Setup | Clean clone: `make seed`, `make evaluate` and the worker all fail with the documented `.env` | Verified | Fixed |
| F-04 | P0 | CI | Web job failed on GitHub: pnpm version not found | Verified | Fixed, unconfirmed until pushed |
| F-05 | P1 | Retrieval | Superseded documents outranked current ones in 50% of affected queries | Verified | Fixed (ADR 0009) |
| F-23 | P1 | Retrieval | Rankings and metrics depended on random chunk IDs: same corpus, different results per database | Verified | Fixed |
| F-06 | P1 | Fine-tuning | Model-backed classifier calls bypassed the investigation budget and trace | Verified | Fixed |
| F-07 | P1 | Fine-tuning | Fine-tuned backend could be shadowed by a newer TF-IDF registry entry | Verified | Fixed |
| F-08 | P1 | Analysis | At-least-once redelivery reported as out-of-order processing | Verified | Fixed |
| F-09 | P1 | CI | Integration tests skip, not fail, when the database is missing | Verified | Fixed |
| F-10 | P1 | Evaluation | No dry run or evaluation-wide spend ceiling for the paid evaluation | Verified | Fixed |
| F-11 | P1 | Evaluation | No live-model evaluation exists; multi-agent value is argued, not measured | Verified | **Open, blocked on keys** |
| F-12 | P1 | Security | Approver and executor identity are free text; one shared token | Verified (documented T12) | Open |
| F-13 | P1 | Fine-tuning | LoRA underperforms TF-IDF; the held-out sets have ~8 independent families | Verified | Explained, not "fixed" |
| F-14 | P2 | Evaluation | Report picked "latest run per kind", so a diagnostic could replace the headline | Verified | Fixed |
| F-15 | P2 | Evaluation | Unrun variants rendered as 0.0 scores | Verified | Fixed |
| F-16 | P2 | Recovery | Corrupted checkpoint fails three times, then needs manual recovery | Verified | Behaviour pinned by test, documented |
| F-17 | P2 | Retrieval | Both sides of a contradiction in context only 50% of the time | Verified | Open |
| F-18 | P2 | Gateway | Retry count was hard-coded | Verified | Fixed |
| F-19 | P2 | Retrieval | Embeddings are lexical hashing, not semantic | Verified | Open, by design for free CI |
| F-20 | P2 | Gateway | Prices are a dated static table | Hypothesis | Open |
| F-21 | P2 | Platform | Postgres as queue, checkpoint store and vector store; one failure domain | Hypothesis | Open, accepted (ADR 0002) |
| F-22 | P2 | Security | Prompt-injection defence relies on pattern flags and structure, not detection | Hypothesis | Open |

Two security scans found nothing: `pip-audit` on the exported lockfile (Python 3.13, `--no-deps`)
and `pnpm audit --prod` both reported *no known vulnerabilities* on 2026-12-02. That is a point-in-time
result, not a guarantee.

## Findings

### Money movement and approvals

**F-01 (P0, verified, fixed): a refund could be executed twice.** The execution ledger
(`simulated_operations`) was keyed per approval. Investigating the same incident twice created two
approval requests for the same duplicate capture. Both could be approved and executed, and both
executions recorded a refund. Re-verification did not catch it, because the simulated ledger does
not change the source data it checks.
*Evidence:* `test_same_refund_cannot_execute_twice_across_investigations` failed before the fix: the
second execution succeeded.
*Fix:* `operation_key()` keys execution by target (sorted payment IDs, aggregate, order). The insert
is `ON CONFLICT DO NOTHING`, and the row that won names the owning approval. A different approval
is refused (`EXECUTION_FAILED`, `approval.execution_refused` in the audit log).
`test_concurrent_execution_of_the_same_refund_runs_once` runs two executions in parallel threads:
exactly one wins.
*Limit:* this gives at most one execution per target *in this database*. Against a real provider,
exactly-once also needs the provider's idempotency key derived from the same operation key, and
reconciliation of timeouts. Nothing in the repository claims exactly-once.

**F-12 (P1, verified, open): identity is asserted, not authenticated.** `ApprovalDecision.approver`
and `ExecuteApproval.actor` are strings from the request body. The only protection is an optional
shared bearer token. The same person can approve and execute. This is already listed as T12 in the
threat model ("not implemented: needs real authentication (OIDC) and role checks"). It is
acceptable for a simulated system and a blocker for anything real.

### Agents and grounding

**F-02 (P0, verified, fixed): single-agent facts were not grounded.** In the single-agent variants,
the model's `facts` went into the report without the grounding that hypotheses get, and into
`remediation_actions`, which builds money-moving recommendations from fact details. A model-asserted
`DUPLICATE_CAPTURE` fact without an `order_id` raised `KeyError` and failed the report. With an
`order_id`, it would have produced a refund recommendation that no deterministic analyser computed,
contrary to ADR 0008.
*Evidence:* `test_single_agent_facts_are_grounded_and_never_drive_actions`.
*Fix:* facts are grounded like hypotheses: no evidence, unknown evidence, or no observation means
rejected and recorded. Single-agent facts are marked `model_asserted`, medium confidence. Only
analyser agents (`telemetry`, `transaction`) can parameterise actions.

### Setup, CI and reproducibility

**F-03 (P0, verified, fixed): the documented setup did not work on a clean clone.** `make setup`
copies `.env.example`, which contains `OPENAI_API_KEY=` with no value. Settings parsed it as an
empty secret, not as missing. The gateway then built an OpenAI client with an empty key, and the
SDK raised `Missing credentials`. `make seed` and `make evaluate` failed. The API accepted a new
investigation, but the worker crashed when it claimed the job, so the investigation stayed
`running`. CI missed it because CI never created a `.env`, and the developer machine
had no `.env` either.
*Evidence:* clean-clone run 1 in the [reproducibility report](REPRODUCIBILITY_REPORT.md);
`tests/unit/test_settings.py`.
*Fix:* blank secrets mean unset. CI now copies `.env.example` like the documented path.

**F-04 (P0, verified, fixed but not yet confirmed): CI web job failed.** First GitHub run
46805062961: `No pnpm version is specified`. `pnpm/action-setup` read the root `package.json`; the
version is pinned in `apps/web/package.json`. Fixed with `package_json_file`. It is confirmed only
when the workflow runs on GitHub, which needs a push.

**F-09 (P1, verified, fixed): integration tests could pass by skipping.** With no database, the
integration suite skipped. A CI misconfiguration would have shown green with 0 integration tests run.
With `ATLAS_REQUIRE_DB=1`, as CI now sets, a missing database is a failure. Verified by pointing at a
closed port: 1 error, not a skip.

### Retrieval

**F-05 (P1, verified, fixed): outdated guidance won.** On the new challenge set, a superseded or
look-alike document ranked above the correct one in the agent's top 5 for 50% of the queries that
have one to avoid, with every configuration. The reranker made it worse (67%). The superseded
timeout runbook recommends the exact behaviour that caused scenario A.
*Fix and trade-offs:* [ADR 0009](../adr/0009-status-aware-retrieval.md). After: 0%.

**F-23 (P1, verified, fixed): retrieval was not reproducible.** Ties in lexical rank and RRF score
are broken by chunk ID, and chunk IDs were random UUIDs. The same corpus and code gave retrieval-v1
lexical MRR 0.766 on the development database and 0.802 on a clean clone. The dry-run plan also
differed (300 vs 318 calls), because different evidence changed the number of supervisor rounds.
Every retrieval number published before the fix depended on one particular ingestion.
*Evidence:* `test_ingestion_ids_are_deterministic_so_rankings_reproduce`. After the fix, a clean
clone and the re-ingested development database give identical retrieval metrics and an identical
plan (see the [reproducibility report](REPRODUCIBILITY_REPORT.md)).
*Fix:* document and chunk IDs are derived from (doc_key, version, checksum) and (document, chunk
index, checksum). The lesson for the metrics: lexical score ties are common on this corpus, so
small MRR differences between configurations are within the tie-breaking effect.

**F-17 (P2, verified, open): contradictions are only half visible.** Both sides of a contradiction
reach the top 5 in 50% of the cases. The consolidator cannot report a contradiction it doesn't see.
Diversity-aware selection would address it; not implemented.

**F-19 (P2, verified, open): the embedder is a lexical hash.** `local:hash-768` keeps CI free and
deterministic. All retrieval numbers are therefore a floor for vector search, and the report says so
on every table. The OpenAI and Gemini embedders are implemented but were not measured (no keys).

### Fine-tuning and the classifier

**F-06 (P1, verified, fixed): untracked model calls.** The LLM classifier called the gateway
without the investigation's budget or trace observer. A fine-tuned or base classifier could spend
outside the investigation limits and did not appear in traces. *Evidence:*
`test_model_backed_classifier_is_traced_and_budgeted`; a real LoRA investigation
(`inv_c20e35bb…`) now shows the MLX call in its trace: 1,577 ms, 101/52 tokens.

**F-07 (P1, verified, fixed): wrong model served.** `build_llm_classifier` chose the most recently
updated registry entry, whatever its provider. Retraining TF-IDF (`make seed`) made `llm-finetuned`
resolve to the TF-IDF entry. Now only fine-tuned providers are considered. *Evidence:*
`test_finetuned_backend_ignores_newer_non_finetuned_registry_entries`.

**F-13 (P1, verified, explained): LoRA lost to TF-IDF.** Test accuracy was 0.500 for LoRA and 0.661
for TF-IDF; on validation, 0.353 and 0.674. Both score 1.000 on training families. Errors come in
whole-family blocks, and the class that fails changes between splits. Each held-out split has about
8 independent families, so the measurement is coarse. Full analysis:
[EXPERIMENT_FINDINGS](../fine-tuning/EXPERIMENT_FINDINGS.md). No retraining was done to improve the
number. TF-IDF remains the default, and the classifier is only a planning hint.

### Domain analysis

**F-08 (P1, verified, fixed): redelivery mistaken for reordering.** Under at-least-once delivery, an
old version delivered again after a newer one made `analyze_event_ordering` report
`OUT_OF_ORDER_PROCESSING`. An idempotent consumer ignores such copies, so this was a false positive
that would point an investigation at the wrong cause. Now only the first application of each version
counts for ordering and state, and copies are reported as `DUPLICATE_DELIVERY`. *Evidence:*
`test_redelivered_event_is_not_reported_as_out_of_order`.

### Evaluation

**F-10 (P1, verified, fixed): the paid evaluation had no plan or ceiling.** Each investigation had a
budget, but nothing bounded the evaluation as a whole, and there was no way to see the cost before
paying it. Added: a dry run with the live routing and prices, mandatory evaluation-wide request,
token and cost ceilings, timeout, retry limit, credentials preflight and interleaved ordering. See
[LIVE_MODEL_EVALUATION](../evaluations/LIVE_MODEL_EVALUATION.md).

**F-11 (P1, verified, open): no live measurement.** The demo evaluation scores 1.00 because rule
policies written alongside the scenarios produce the hypotheses. That shows the plumbing works, not
that a model reasons well, and RESULTS.md says so. Whether multi-agent beats single-agent on
quality is not measured. Blocked on API keys and spend approval (about $1.28 expected, $3 ceiling).

**F-14, F-15 (P2, verified, fixed): report selection and empty rows.** `eval-report` used the
latest run of each kind, so a diagnostic run silently replaced the headline. Sections are now
selected explicitly. Variants that never ran showed 0.0 scores; they now show "not run" and the
reason.

### Durability

**F-16 (P2, verified, documented): corrupted checkpoint.** Corrupting the checkpoint blobs of a
finished investigation and requeuing it makes each of the three attempts fail with
`ValueError: unexpected end of file`. The investigation ends `failed`, the error is recorded, and no
report is produced. It never reports from stale or corrupt state, which is the important property.
It does not recover by itself. The recovery procedure is to delete the thread's checkpoints and
requeue; `test_lost_checkpoint_restarts_cleanly` shows that it restarts cleanly without duplicate
evidence or approvals. *Evidence:*
`test_corrupted_checkpoint_fails_visibly_and_never_reports_stale_state`.

### Gateway and platform

**F-18 (P2, verified, fixed):** the retry count was a constant. Now `ATLAS_MODEL_MAX_ATTEMPTS`
(1–5), and evaluations record it.

**F-20 (P2, hypothesis):** cost is computed from a static price table dated 2025. Provider prices
change. Costs are labelled with that date, and an unpriced model is counted as unknown, not zero.
Before a real budget decision, check the table against current price lists.

**F-21 (P2, hypothesis):** PostgreSQL holds the domain data, job queue (`SKIP LOCKED` leases), LangGraph
checkpoints and vectors. That is simple to operate and transactional, but it is one failure domain,
and queue polling and vector search compete for the same resources. At the demo's scale this is
not measurable. ADR 0002 records the decision and when to revisit it.

**F-22 (P2, hypothesis):** documents with injection patterns are flagged, tools are read-only and
allowlisted, and money is computed by code. That limits what an injection can *do*, but detection
is pattern-based. A novel injection will not be flagged, and can still bias a hypothesis. Grounding
rejects uncited claims; it cannot reject a cited but wrong interpretation.

## What was checked and found sound

* Import contracts (3) hold. Tools are typed, read-only and scoped to one incident.
* Crash in the middle of a parallel step resumes from the checkpoint: only the crashed node runs
  again (`test_worker_crash_resumes_from_checkpoint_without_redoing_completed_work`).
* Evidence and approval writes are idempotent across restarts.
* Prompt and completion text are not stored or logged by default; trace payloads are redacted
  (pattern-based, best effort).
* Money amounts are `Decimal` and computed by analysers; execution re-verifies against current data.
* The fine-tuning split is grouped by template family, with leakage checks. The served adapter is the
  validation-selected checkpoint (verified byte for byte).
