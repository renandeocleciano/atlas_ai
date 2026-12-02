# ADR 0001: LangGraph for agent orchestration

Status: accepted · 2026-12

## Context

Investigations are multi-step: plan, gather evidence in parallel, consolidate, optionally loop for
more evidence, validate, write a report. Each step may call models and tools, may fail, and must be
resumable after a worker crash. We need explicit control over the graph (which node runs next and
why), typed state, parallel fan-out with deterministic merge, and durable checkpoints. We do not
want a framework that hides control flow inside a prompt loop.

## Decision

Use LangGraph (1.2) `StateGraph` with:

* explicit nodes and edges (`agents/graph.py`), conditional edges only where a routing function in
  code decides (`after_consolidate`), and `Send` for parallel specialists;
* a `TypedDict` state with additive reducers so parallel branches merge without overwriting;
* `PostgresSaver` checkpoints with `durability="sync"` (see ADR 0006).

Model calls go through our own gateway, not LangChain chat-model classes, so provider routing,
budgets and cost accounting stay in one place.

## Alternatives

* **Hand-written state machine + job queue.** Full control, but we would re-implement checkpointing,
  per-super-step parallelism and resume semantics, which is exactly where bugs live.
* **Prompt-driven agent frameworks (ReAct loops, CrewAI, AutoGen-style chats).** Fast to demo, but
  control flow lives in model output; hard to bound, test or audit.
* **Temporal / durable-execution engines.** Excellent durability, but a second runtime to operate
  and heavier than this system needs today.

## Consequences

* The workflow topology is code that can be unit-tested with deterministic providers; the dashboard
  renders the same topology.
* Resume is a first-class operation (`invoke(None)` on the thread), tested by crash-injection tests.
* We depend on LangGraph's checkpoint schema; its tables are owned and migrated by LangGraph
  (`atlas migrate` calls `setup()`), not by Alembic.

## Trade-offs

We accept a framework dependency on a fast-moving library in exchange for not owning checkpoint and
parallel-merge semantics. Upgrades must be checked against the crash/resume tests. LangGraph's
higher-level prebuilt agents are deliberately not used; they would reintroduce hidden control flow.
