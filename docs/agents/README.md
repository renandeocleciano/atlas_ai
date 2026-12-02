# Agents

```mermaid
flowchart LR
    START((start)) --> intake
    intake --> plan
    plan -- Send --> telemetry & transaction & retrieval
    telemetry & transaction & retrieval --> consolidate
    consolidate -- "more evidence needed<br/>and round < max" --> plan
    consolidate --> validate
    validate --> report
    report --> END((end))
```

Single-agent variants replace everything between `intake` and `report` with one `single_agent`
node (a bounded tool loop, at most 6 steps).

| Node / agent | Responsibility | Tools (allowlist) | Model task | Output contract |
|---|---|---|---|---|
| `intake` (supervisor) | Load the incident and inventory; run the classifier in the `*_classifier` variant | `get_incident_overview` | none (classifier via its port) | state: incident, inventory, classification |
| `plan` (supervisor) | Choose specialists, objectives and retrieval queries for this round | none | `plan_investigation` | `InvestigationPlanOutput` |
| `telemetry` | Logs, spans, metrics → deterministic telemetry analysis (timeouts, retries, retry storms, latency, locks, pool saturation), timeline; model interprets | `search_logs`, `get_trace_spans`, `get_metrics` | `interpret_evidence` | `AgentResult` (facts + hypotheses) |
| `transaction` | Payments, ledger, domain events, snapshots → deterministic payment/ledger/ordering analysis; model interprets | `get_payment_attempts`, `get_ledger_entries`, `get_domain_events`, `get_state_snapshots` | `interpret_evidence` | `AgentResult` |
| `retrieval` | Hybrid search over runbooks, contracts, architecture notes, postmortems; flags injection-like chunks | `search_documents` | none | `AgentResult` (document evidence) |
| `consolidate` (supervisor) | Merge specialist findings into ranked hypotheses; may request one more round of retrieval | none | `interpret_evidence` | `ConsolidationOutput` |
| `validate` (risk) | Ground every claim (citations must exist; facts need observational evidence), then an independent critique that can downgrade or reject hypotheses | none | `validate_findings` (different model family when live) | `ValidationOutput` + grounding issues |
| `report` | Build remediation actions **in code** from analyser output; model writes the narrative; assemble citations and provenance | none | `synthesize_report` | `InvestigationReport` |

Design rules that hold for every node:

* **Facts come from analysers, not models.** A model can propose a hypothesis citing evidence IDs; it
  cannot add a fact or set an amount.
* **Every model output is a validated schema** (`extra="forbid"`); one repair attempt, then the node
  degrades (facts-only) and records the error instead of failing the investigation.
* **Every call is traced** (`model_call` per attempt, `tool_call` per tool use), budgeted, and
  checkpointed at the end of the super-step.
* **Cancellation** is checked between steps; **budget exhaustion** produces a partial report.
* The supervisor loops at most `ATLAS_MAX_SUPERVISOR_ROUNDS` (default 2), and only when consolidation
  asked for more evidence.

See [ADR 0005](../adr/0005-explicit-tool-permissions.md) and
[ADR 0007](../adr/0007-when-multi-agent-is-justified.md).
