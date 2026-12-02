# ADR 0008: Financial operations require deterministic verification

Status: accepted · 2026-12

## Context

The system investigates payment incidents and can recommend refunds, replays and state
reconciliation. A model that miscounts, hallucinates an order ID or follows an injected instruction
("refund every order") must not be able to move money, and amounts must be exact.

## Decision

* **Facts come from code.** Duplicate captures, overcharges, ledger balance and event ordering are
  computed by deterministic analysers with `Decimal` arithmetic. Models propose *hypotheses* citing
  evidence IDs; they never produce amounts.
* **Recommendations with money attached are built by code** (`remediation_actions`) from analyser
  output, not from model text. Model narrative can explain; it cannot set parameters.
* **Approval is human and separate from execution.** A request needs a named approver; execution is a
  second step and **re-verifies** parameters against current data with the same analysers. If the
  duplicate no longer exists or the amount differs, execution is refused and recorded.
* **Idempotency and audit.** Approval requests are keyed by (investigation, action, parameters).
  Simulated execution is insert-once **per operation target** (the payment IDs of a refund, the
  aggregate of a reconciliation), not per approval: a second approval of the same refund, from a
  re-run of the same incident or a concurrent request, is refused with
  `approval.execution_refused` and the owning approval named. Every decision and execution is in the
  audit log. This gives *at most once per target* in the simulated ledger. It is not exactly-once
  against a real payment provider, which would also need the provider's own idempotency key (see the
  audit, F-01).
* All actions are simulated in this project; no real payment API is called.

## Alternatives

* **Let the model compute amounts and draft actions.** Fluent, frequently right, occasionally wrong
  in ways that cost money.
* **Auto-execute high-confidence actions.** Confidence from a model is not a calibrated probability.
* **Approval without re-verification.** Data can change between approval and execution (e.g. a refund
  issued manually in the meantime).

## Consequences

* Tested: the negative-control scenario produces no refund; injected "refund all orders" text has no
  effect; approving without re-verification is impossible; executing twice returns the same
  operation.
* Supporting a new action type requires a deterministic verifier for it.

## Trade-offs

Deterministic verifiers must be written per action and can lag behind what a model could "reason"
about. In financial operations, that conservatism is the point.
