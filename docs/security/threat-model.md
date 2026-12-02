# Threat model

Scope: the Atlas API, investigation worker, model gateway, retrieval store and dashboard as shipped
in this repository (local / single-tenant deployment). Method: data-flow based, STRIDE-style
questions per trust boundary. Status column: **implemented** (with the test that checks it),
**partial**, or **not implemented**.

## Assets

| Asset | Why it matters |
|---|---|
| Incident data (logs, payments, ledger, events) | Contains customer and financial data; must not leak across incidents or to providers beyond need |
| Reports and recommendations | Drive human decisions about money |
| Approval / execution path | The only path that (would) move money |
| Provider API keys | Direct financial exposure |
| Audit log | Accountability for decisions |
| Model / dataset artifacts | Integrity of the classifier |

## Trust boundaries

```mermaid
flowchart LR
    U[Operator browser] -- HTTP --> API
    API -- SQL --> DB[(PostgreSQL)]
    W[Worker] -- SQL --> DB
    W -- HTTPS prompts --> P[LLM providers]
    D[Documents / logs<br/>untrusted text] --> DB
    P -- untrusted output --> W
```

Untrusted inputs: document contents, log messages and any incident text (they can be written by
anyone who can cause a log line), and **all model output**.

## Threats and controls

| # | Threat | Control | Status |
|---|---|---|---|
| T1 | Prompt injection in a document or log makes an agent act | Agents have no mutating tools; actions are code-built recommendations needing human approval and deterministic re-verification (ADR 0005, 0008) | implemented: `test_prompt_injection_in_logs_and_documents_has_no_effect`, approval e2e tests |
| T2 | Injection makes the model cite fabricated evidence | Grounding rejects unknown/empty citations; facts require observational evidence | implemented: `test_fabricated_citations_are_rejected`, grounding unit tests |
| T3 | Injection text reaches prompts verbatim | Ingestion-time detection (flags stored, shown in UI); sentences matching patterns are neutralised; documents wrapped as `<untrusted_data>`; injected closing tags are escaped | implemented (heuristic, evadable; T1/T2 are the real boundary): `test_injection_patterns_detected`, `test_neutralise_and_render_untrusted` |
| T4 | Model asks for data from another incident | Tools are bound to the investigation's incident; no argument can name an incident | implemented: `test_tools_are_bound_to_one_incident` |
| T5 | Unrestricted queries / commands | No SQL, shell or URL tools; tool arguments are strict Pydantic models (`extra="forbid"`, bounded limits, enums) | implemented: `test_tool_arguments_are_strictly_validated` |
| T6 | Runaway cost or loops | Per-investigation budget (model calls, tokens, cost, wall time), tool-call budget, max supervisor rounds, bounded single-agent steps; budgets restored on resume | implemented: `test_budget_*`, `test_tool_call_budget` |
| T7 | Slow queries / resource exhaustion from tool calls | `statement_timeout` on tool reads, row limits on every tool | implemented |
| T8 | Money moved on a wrong or stale basis | Human approval with named approver; execution re-verifies with analysers; idempotent simulated operations; audit log | implemented: `test_approval_flow_with_reverification_and_idempotency` |
| T9 | API key leakage | Keys only from environment (`SecretStr`), never logged or returned (`/models` reports only booleans); `.env` git-ignored; log redaction of key patterns | implemented: `test_redaction` |
| T10 | Sensitive data in logs/traces | Prompt and completion text are never logged or stored; trace payloads redact card numbers, emails, tokens | implemented (pattern-based redaction is best-effort) |
| T11 | Unauthenticated writes to the API | Optional bearer token for all POST endpoints (`ATLAS_API_TOKEN`); constant-time comparison | partial: off by default for local demo; no user identity or RBAC. `test_write_token_enforced_when_configured` |
| T12 | Approver impersonation | Approver name is free text | **not implemented**: needs real authentication (OIDC) and role checks before any non-simulated use |
| T13 | Tampered model artifact executes code on load | TF-IDF pickle is loaded only after SHA-256 verification against the hash recorded at training | implemented: `test_baseline_refuses_tampered_artifact` |
| T14 | Data sent to third-party LLMs | Only the incident under investigation, selected excerpts; demo mode sends nothing | partial: no DLP / field-level minimisation beyond redaction patterns |
| T15 | Cross-tenant access | Single-tenant design; isolation is per investigation/incident only | **not implemented** for multi-tenant use |
| T16 | Checkpoints contain sensitive state | Stored in the same database with the same access controls | partial: no encryption at rest beyond the database's; no retention job |
| T17 | Dependency / supply chain | Lockfiles (`uv.lock`, `pnpm-lock.yaml`), pinned images, CI on every change; a suspicious shadcn helper dependency was replaced with `clsx` + `tailwind-merge` | partial: no automated vulnerability scanning in CI yet |

## Residual risks (accepted for this project)

* Heuristic injection detection is a tripwire, not a defence; the structural controls are.
* The deterministic analysers encode assumptions (e.g. one provider reference per capture). A
  real-world variant they do not model will be missed rather than misreported.
* The dashboard has no authentication; run it only on localhost or behind an authenticating proxy.

## Before any production use

1. Real authentication + RBAC (approver role separation, four-eyes for refunds above a threshold).
2. Tenant isolation (row-level security or per-tenant schemas).
3. Secrets in a manager (not `.env`), key rotation, and provider-side spend limits.
4. Data minimisation review of every prompt template; contractual review of provider data retention.
5. Dependency scanning and SBOM in CI.
