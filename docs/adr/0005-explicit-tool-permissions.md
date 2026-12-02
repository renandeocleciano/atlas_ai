# ADR 0005: Agents use typed, allowlisted, read-only tools

Status: accepted · 2026-12

## Context

Agents read untrusted text (logs, documents, model output). Any of it can contain instructions.
Agents must gather evidence about one incident, and nothing else. The blast radius of a manipulated
or simply wrong model must be bounded structurally, not by prompt wording.

## Decision

* Tools are code (`application/tools.py`), each with a Pydantic argument model
  (`extra="forbid"`, bounded limits, enumerated values). There is no SQL, shell or URL tool.
* Every tool is read-only and bound to the investigation's incident in a `ToolContext`; no argument
  can name another incident.
* `AGENT_PERMISSIONS` maps each agent to the tools it may call; calls outside it raise and are traced
  as `rejected`. Tool calls count against a per-investigation budget.
* Results return records with stable evidence IDs; only IDs that tools actually returned can be cited.
* Anything that changes state (refunds, replays, reconciliation) is not a tool: it is a
  recommendation that becomes an approval request (ADR 0008).

## Alternatives

* **Text-to-SQL over the incident database.** Flexible, but a model-written query is an injection
  vector and hard to bound (cost, data scope).
* **Generic HTTP/shell tools in a sandbox.** Sandboxing reduces but does not remove risk, and makes
  evidence provenance unclear.
* **Single tool set shared by all agents.** Simpler, but a manipulated retrieval agent could read
  payments data it does not need.

## Consequences

* Prompt injection can at worst make an agent cite the wrong records or skip evidence; it cannot
  exfiltrate other incidents or act. Tests cover permission denial, argument rejection and budgets.
* Adding a capability means writing a tool, its argument model and a permission entry: reviewable.

## Trade-offs

Agents cannot ask questions the tools do not anticipate. We prefer a smaller, auditable surface; the
single-agent baseline uses the same tools so comparisons stay fair.
