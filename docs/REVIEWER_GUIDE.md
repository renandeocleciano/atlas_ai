# Reviewer guide

A route through the repository for a technical reviewer with about an hour. Every claim below links
to the code or the run that supports it. Start with the [audit](reviews/PRINCIPAL_ENGINEERING_AUDIT.md)
if you want the problems first.

## 1. In five minutes

```bash
git clone https://github.com/renandeocleciano/atlas_ai.git && cd atlas_ai
make setup up migrate seed      # ~30 s once dependencies are cached; no API keys needed
make test                       # unit + integration + e2e against a real PostgreSQL
make api   # terminal 1          make worker   # terminal 2          make web   # terminal 3
```

Open <http://localhost:3000>, choose **Incidents → "Customers report being charged twice at
checkout" → Start investigation**. A clean-clone run of exactly these steps is recorded in the
[reproducibility report](reviews/REPRODUCIBILITY_REPORT.md), including the run where it failed and
what was fixed.

## 2. The core idea in five files

| Read | Why it matters |
|---|---|
| [`domain/evidence.py`](../packages/atlas/domain/evidence.py), `ground_findings` | Every model claim must cite evidence that exists and was observed; anything else is rejected and recorded. This is the line between "the model said" and "the system knows". |
| [`domain/analysis/payments.py`](../packages/atlas/domain/analysis/payments.py) | Duplicate captures, idempotency-key reuse, ledger balance: computed with `Decimal`, not by a model. |
| [`agents/nodes/report.py`](../packages/atlas/agents/nodes/report.py), `remediation_actions` | Money-moving recommendations are built from analyser facts only. Model text can explain an action; it cannot set its parameters. |
| [`application/approvals.py`](../packages/atlas/application/approvals.py) | Human approval, re-verification at execution time, and an execution ledger keyed by operation target (at most once per refund). |
| [`application/tools.py`](../packages/atlas/application/tools.py), `AGENT_PERMISSIONS` | Typed, read-only, allowlisted tools per agent, bound to one incident. No SQL, shell or URL tool exists. |

## 3. Orchestration and durability

| Read | What to look for |
|---|---|
| [`agents/graph.py`](../packages/atlas/agents/graph.py) | Two graphs: supervisor → parallel specialists (`Send`) → consolidate → cross-family validation → report, and the single-agent baseline. Both use the same tools and grounding. |
| [`agents/runtime.py`](../packages/atlas/agents/runtime.py) | Every model call goes through `call_model`: budget, trace event and degradation on invalid output. |
| [`infrastructure/repositories/investigations.py`](../packages/atlas/infrastructure/repositories/investigations.py) | `FOR UPDATE SKIP LOCKED` job queue with leases and heartbeats. |
| [`tests/integration/test_queue_and_recovery.py`](../tests/integration/test_queue_and_recovery.py) | A worker crash in the middle of a parallel step resumes from the PostgreSQL checkpoint; only the crashed node runs again. Lost and corrupted checkpoints are tested too. |

## 4. Model gateway

[`model_gateway/gateway.py`](../packages/atlas/model_gateway/gateway.py) has a routing table per task,
retries with backoff, and fallbacks recorded as such. The validator is pinned to a *different* model
family and has no fallback, so a same-family critic never silently replaces it. Prices are dated
(`pricing.py`), and an unpriced call counts as unknown, not zero.

## 5. Evidence for the evaluation claims

| Claim | Where it is measured |
|---|---|
| Status-aware retrieval stops outdated runbooks outranking current ones (0.50 → 0.00) | [RESULTS.md, challenge set](evaluations/RESULTS.md#retrieval-challenge-set), [ADR 0009](adr/0009-status-aware-retrieval.md) |
| TF-IDF beats a LoRA-tuned 0.5B model, and why | [EXPERIMENT_FINDINGS](fine-tuning/EXPERIMENT_FINDINGS.md): test, validation and memorisation runs |
| Multi-agent vs single-agent with live models | **Not measured yet.** [LIVE_MODEL_EVALUATION](evaluations/LIVE_MODEL_EVALUATION.md) has the design, dry-run cost plan and blocker |
| Demo investigation scores of 1.00 | Plumbing only: rule policies, labelled as such everywhere |

Every run is preserved as JSON in [`experiments/`](../experiments/README.md).

## 6. Tests worth reading

* `tests/contracts/test_contracts.py::test_runtime_code_never_reads_evaluation_answers`: runtime code
  cannot import the labelled answers.
* `tests/end_to_end/test_api_flow.py::test_same_refund_cannot_execute_twice_across_investigations`
  and `tests/integration/test_queue_and_recovery.py::test_concurrent_execution_of_the_same_refund_runs_once`.
* `tests/unit/test_workflow.py::test_single_agent_facts_are_grounded_and_never_drive_actions`.
* `tests/unit/test_event_and_telemetry_analysis.py::test_redelivered_event_is_not_reported_as_out_of_order`.
* `tests/integration/test_persistence_and_retrieval.py::test_ingestion_ids_are_deterministic_so_rankings_reproduce`.

## 7. Decisions to challenge

The [ADRs](adr/README.md) record what was chosen and what it costs. These are the ones most worth
arguing with:

* [0007](adr/0007-when-multi-agent-is-justified.md): multi-agent is justified only if it measurably
  beats a single agent with the same tools. That has not been measured yet.
* [0002](adr/0002-postgresql-and-pgvector.md): one PostgreSQL for data, queue, checkpoints and vectors.
* [0004](adr/0004-separate-retrieval-and-fine-tuning.md): fine-tuning only for classification, never
  for knowledge.
* [0009](adr/0009-status-aware-retrieval.md): demote rather than drop superseded documents.

The candid answers to "would you deploy this?" are in the
[assessment](reviews/PRINCIPAL_ENGINEERING_ASSESSMENT.md).
