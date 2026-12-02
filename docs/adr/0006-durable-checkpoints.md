# ADR 0006: Agent workflows need durable checkpoints

Status: accepted · 2026-12

## Context

An investigation makes several model calls and dozens of tool calls over seconds to minutes. Workers
crash, deploys restart processes, providers time out. Re-running a whole investigation after a late
failure wastes money (paid model calls) and can produce a *different* answer, which is confusing in an
incident.

## Decision

* LangGraph `PostgresSaver` checkpoints after every super-step with `durability="sync"`, keyed by
  investigation ID (thread ID).
* Jobs are claimed with a lease that a heartbeat extends; expired leases are reclaimed by another
  worker. On a new attempt, if the thread has pending nodes the worker resumes (`invoke(None)`);
  completed nodes, including siblings that finished in the failed super-step, are not re-run.
* Side effects outside the graph are idempotent: evidence rows are keyed by (investigation, evidence
  ID); approval requests by a hash of (investigation, action, parameters).
* The budget is restored from persisted model-call totals on resume, so a crash cannot reset limits.

## Alternatives

* **No checkpoints; retry from scratch.** Simple, but repeats paid calls and may change conclusions.
* **Persist only the final report.** Loses partial progress and the ability to inspect intermediate
  state.
* **Asynchronous checkpoint writes.** Faster, but a crash can lose the last completed step.

## Consequences

* Tested: a crash injected in one specialist resumes without re-running intake, plan or the sibling
  specialist (in-memory and PostgreSQL tests); a deleted checkpoint restarts cleanly without
  duplicating evidence or approvals.
* Checkpoint tables grow with every step; retention/cleanup is an operational task (not automated
  yet).

## Trade-offs

Synchronous checkpointing adds a database write per super-step (milliseconds, negligible next to
model latency). Checkpoints contain workflow state, which includes evidence excerpts; they are
treated as sensitive data with the same access controls as the rest of the database.
