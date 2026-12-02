# ADR 0009: Superseded documents rank after current ones

Status: accepted · 2026-12

## Context

Runbooks and architecture notes go out of date but are rarely deleted. The review added two
superseded documents to the corpus: a 2023 payments-timeout runbook that tells operators to retry
with a *fresh* idempotency key, which is the very behaviour behind scenario A's duplicate charges,
and 2022 ledger notes that call a mismatch under 24 hours "expected lag". Both are written in the
same vocabulary as the current guidance, so lexical and vector search rank them highly.

On the 15-query challenge set (`retrieval-challenge-v1`), in the agent's own window (k=5), a
superseded or look-alike document ranked above the correct one for **50%** of the queries that have
one to avoid, with every retrieval configuration. The term-coverage reranker made it worse (67%):
it scores relevance, and an outdated runbook *is* relevant.

## Decision

* Front matter `status: superseded` is stored with each chunk and returned with every search result.
* The production search (`bootstrap.py`) moves superseded results after current ones **within the
  top k**. It does not filter them out and does not partition before truncation: an earlier version
  that did made superseded documents vanish from the window entirely, and a unit test caught it.
* Superseded evidence is labelled in two places: `[superseded]` in the evidence summary, and
  "SUPERSEDED: historical guidance, do not follow" in the consolidation prompt.
* The production search uses no reranker. With status ordering in place, the reranker did not
  improve the challenge checks and added latency.

## Consequences

* Measured on reproducible runs (deterministic chunk IDs; a clean clone gives identical numbers).
  Challenge set (`eval_rag_63522b2e…`): superseded outranks primary falls from 0.500 to **0.000**,
  and MRR for the primary document rises from 0.628 to 0.763. Original 32-query set
  (`eval_rag_8f57e572…`): `hybrid_rrf_status` matches or beats `hybrid_rrf` on every quality column
  (MRR 0.860 vs 0.854, R@5 0.911 vs 0.880). p50 latency is equal on that set (4.0 ms) and higher on
  the challenge set (6.1 vs 4.5 ms). At this sample size, the ordering step's cost cannot be
  separated from measurement variation. Earlier runs (`eval_rag_62f51ad7…`, `eval_rag_e7085ecb…`)
  used random chunk IDs and are kept for the record.
* Trade-off: when the question is *about* history ("what did we do in 2023?"), the superseded
  document is still in the window, but below the current one. That is a deliberate bias towards
  current guidance.
* The status is only as good as the front matter. A stale document that nobody marked is treated as
  current. Marking documents is an editorial process this system cannot enforce.
* Remaining gap: for contradictory documents, both sides are in the top 5 only 50% of the time
  (`all_sides_in_top5_rate`). Showing a contradiction requires both sides in context. Fixing that
  would need diversity-aware selection (MMR or per-document caps). That is not implemented.
* The numbers come from a lexical hashing embedder (`local:hash-768`). A semantic embedding model
  would change them; the challenge set is there to re-measure when one is configured.
