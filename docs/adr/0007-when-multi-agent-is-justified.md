# ADR 0007: When multi-agent orchestration is justified

Status: accepted · 2026-12

## Context

"Multi-agent" is often used where one model with tools would do. Extra agents add latency, cost,
coordination failure modes and more prompts to maintain. The question must be answered with an
experiment, not by default.

## Decision

Use a supervisor with three specialists (telemetry, transaction, retrieval), a validation (critic)
step and a report step **because**:

1. **Different evidence needs different, least-privilege tools** (ADR 0005). A transaction specialist
   that can read payments and the ledger but not documents is a security property, not an
   organisational chart.
2. **Independent evidence gathering parallelises**, and deterministic analysers per domain produce
   facts before any model interprets them.
3. **A separate critic** with a different model family (live routing) is a check against a single
   model's blind spots.

And measure it: the evaluation runs `single_agent` and `single_agent_rag` baselines with the same
tools, plus `multi_agent_no_validation` as an ablation, and reports accuracy, unsupported-claim rate,
latency, tokens and cost per variant.

## Alternatives

* **Single agent with all tools.** Fewer calls and less latency; weaker isolation; relies on one model
  to both gather and judge evidence.
* **Many fine-grained agents (one per data source).** More coordination than the problem needs.
* **Debate / voting among identical agents.** Expensive; correlated errors when models share a family.

## Consequences

* Multi-agent must earn its cost in the evaluation. If live results show the single-agent baseline
  matching it on accuracy and unsupported claims at lower cost, the right decision is to simplify.
* In demo mode single-agent variants are skipped (no deterministic policy for free-form tool use), so
  this comparison is only meaningful with live models.

## Trade-offs

Multi-agent costs roughly 6-7 model calls per investigation in this design versus up to 6 for the
single-agent loop, plus orchestration complexity. We accept that for isolation and independent
validation, and keep the baseline in the evaluation so the trade-off stays visible.
