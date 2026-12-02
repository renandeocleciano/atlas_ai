# Principal engineering assessment

Answers to the twelve review questions, based on the code at the end of the review. Where an answer
depends on something not measured, it says so. "Measured" means a committed run in `experiments/`
or a test; "designed" means the code does it but no experiment shows it pays off.

## 1. Why does Atlas AI use multiple agents?

Three reasons in the code, and one that has not been shown:

* **Least privilege per role.** `AGENT_PERMISSIONS` (`application/tools.py`) gives the telemetry,
  transaction and documents specialists disjoint read-only tool sets. A prompt injection in a
  retrieved document reaches an agent that cannot read payments, and none can write. A single agent
  needs the union of all permissions.
* **Facts from code, judgment from models.** Specialists run deterministic analysers and return
  observations. The consolidator works on facts with evidence IDs, not raw logs.
* **An independent critic.** Validation is routed to a different model family (gemini-2.5-flash
  against gpt-5-mini) with no fallback, to reduce correlated errors.
* **Not shown: better answers.** The dry run shows the multi-agent path sends *fewer* input tokens
  per investigation than the single agent (about 8.0k vs 12.7k), because each specialist sees a
  narrow slice. It makes more calls (6 vs 4). Whether it finds the root cause more often has not been
  measured with real models ([LIVE_MODEL_EVALUATION](../evaluations/LIVE_MODEL_EVALUATION.md)).
  ADR 0007 makes the multi-agent design conditional on that measurement. Until it runs, the design is
  justified by the safety properties above, not by quality.

## 2. Under what conditions would a single agent be better?

* **Small, single-source incidents.** When the evidence is in one log stream, planning, fan-out and
  consolidation are overhead: two extra calls and the latency of a supervisor round.
* **Exploratory problems.** A single agent keeps everything it has read in one context and can follow
  a thread. The multi-agent consolidator only sees what specialists chose to report. Information
  dropped at that boundary is lost; the "missing evidence" request loop is limited to 2 rounds.
* **When the critic does not catch errors.** If live data shows the validator rarely changes an
  outcome, `multi_agent_no_validation` (5 calls) or a single agent would be cheaper for the same
  result. The ablation variant exists to measure exactly that.
* **Debuggability.** One trace is easier to read than a graph with parallel branches.

## 3. What measurable benefit does RAG provide?

At the retrieval level, measured, and both runs reproduce exactly on a clean clone:

* On the original 32-query set (`eval_rag_8f57e572…`), production hybrid status-aware search has
  recall@5 0.911 and MRR 0.860. Lexical alone: 0.880 and 0.753. Vector with the hashing embedder:
  0.820 and 0.846.
* On the 15-query challenge set (`eval_rag_63522b2e…`), status-aware ranking cut "an outdated
  document outranks the current one" from 50% to 0%. That runbook prescribes the bug behind
  scenario A, so this is the most consequential retrieval result in the repository.

At the investigation level, **not measured**. `single_agent` against `single_agent_rag` is the
controlled comparison, and it needs live models. In demo mode, the documents specialist adds
citations to the report, but rule policies decide the conclusions, so the demo cannot show that
documents changed an outcome. Vector numbers are a floor, because the local embedder is a lexical
hash.

## 4. Why was fine-tuning attempted?

Classification is the one task in the system that fits fine-tuning: a fixed label set, a structured
output, many cheap examples, and no need for knowledge that changes, which belongs in retrieval
([ADR 0004](../adr/0004-separate-retrieval-and-fine-tuning.md)). The question was whether a small
local model, free, private and about 0.5 s per call, could replace prompting a large API model for the
supervisor's first hint. LoRA did improve the 0.5B model a lot: macro F1 went from 0.154 zero-shot
and 0.303 few-shot to 0.434, with 100% valid JSON on test.

## 5. Why did a simpler classifier perform better?

TF-IDF scored 0.661 test accuracy and LoRA 0.500; on validation families, 0.674 and 0.353. Both
reach 1.000 on training families. Each class has only three training template families, and LoRA
learned their wording. On an unseen family its predictions move in whole-family blocks, and *which*
class fails changes between splits (DUPLICATE_CAPTURE: 28/28 on test, 0/28 on validation). TF-IDF
also fails by family, but in smaller pieces, because a linear model over thousands of n-grams
gets partial evidence from overlapping vocabulary. The held-out sets have about 8 independent
families each, so the gap of about 0.16 is roughly one family. Nothing was retrained to change it.
Full analysis: [EXPERIMENT_FINDINGS](../fine-tuning/EXPERIMENT_FINDINGS.md).

LoRA is better at abstaining (0.893 vs 0.188), which matters for a hint that should say "not sure".

## 6. How are agent permissions controlled?

* **Allowlist per agent** (`AGENT_PERMISSIONS`). A call outside it raises `ToolPermissionError`, which
  is recorded and returned to the model as an error, not executed.
* **Typed arguments** with closed schemas: unknown fields are rejected
  (`test_tool_argument_schemas_reject_unknown_fields`).
* **Bound to one incident.** Tools receive a context for one `incident_id`; the incident ID is not an
  argument the model can change (`test_reader_is_scoped_to_one_incident`).
* **Read-only.** There is no SQL, shell, URL or write tool. Approvals are created by the report
  builder from analyser facts, not by an agent.
* **Budgets.** Up to 60 tool calls per investigation; plan output is constrained to enums, so a plan
  cannot request a tool or agent that does not exist.

The limit: permissions are enforced in-process. A compromise of the worker process bypasses them.
That is acceptable for read-only tools over one database role and not for anything with side effects.

## 7. How does the system handle partial failures?

| Failure | Behaviour | Evidence |
|---|---|---|
| Provider timeout or 5xx | Retries with backoff (`ATLAS_MODEL_MAX_ATTEMPTS`), then the routed fallback, recorded as a fallback. Pinned tasks never fall back | gateway unit tests |
| Invalid model output | One repair attempt, then the node degrades: facts only, no hypotheses | `test_workflow.py` |
| Planner, consolidator or narrative unavailable | Fallback plan / "consolidation unavailable" in missing evidence / deterministic summary marked "Narrative unavailable" | node code, workflow tests |
| Validator unavailable | Report is produced with `critique_unavailable` and the reason. It is never silently replaced by a same-family critic | `risk.py` |
| Budget exhausted | A `budget` trace event with usage, then the remaining nodes degrade | `test_workflow.py` |
| Retrieval outage | Documents specialist reports the gap; the investigation continues | workflow tests |
| Worker crash | Lease expires; another worker resumes from the last checkpoint; only the interrupted node runs again | `test_worker_crash_resumes_…` |
| Lost checkpoint | Restarts from scratch with no duplicate evidence or approvals | `test_lost_checkpoint_restarts_cleanly` |
| Corrupted checkpoint | Fails all attempts, ends `failed` with the cause, no report. Needs manual recovery | `test_corrupted_checkpoint_…` |

## 8. What consistency guarantees exist?

* **Job processing is at-least-once.** `SKIP LOCKED` claims with leases and heartbeats mean that two
  workers do not run the same job at once while the lease is live. After a crash, a job runs again.
* **Graph nodes are at-least-once.** Checkpoints are written per super-step; a node interrupted by a
  crash runs again on resume. So every side effect a node causes must be idempotent, and is:
  evidence rows are keyed by (investigation, evidence ID); approval requests by (investigation,
  action, parameters).
* **Execution is at most once per target**, in the simulated ledger. A refund of a given set of
  payments can be recorded once, whichever approval and however many concurrent requests
  (`test_concurrent_execution_of_the_same_refund_runs_once`).
* **No exactly-once claim.** Against a real payment provider, at-most-once in our database does not
  prevent a refund that the provider applied while our write failed. That needs the provider's
  idempotency key and reconciliation, which do not exist because there is no real provider.
* **Reads:** single PostgreSQL primary, so the API reads its own writes. Reports are written once
  at the end of a run.

## 9. How are costs controlled?

* **Per investigation:** 40 model calls, 200k tokens, $1.00 and 600 s of wall time by default; at
  most 2 supervisor rounds and 60 tool calls. Checked before each call, enforced by the gateway,
  restored on resume.
* **Routing:** small models (gpt-5-mini, gemini-2.5-flash) for every task; the router records which
  model actually ran.
* **Evaluations:** a free dry run with live routing and prices; mandatory request, token and cost
  ceilings for paid runs; `--confirm-cost`; interleaved order, so stopping early leaves every
  variant with the same number of repeats.
* **Honest accounting:** prices are dated, an unpriced call is "unknown", not zero, and every call is
  stored with tokens and cost.
* **Gaps:** no organisation-wide budget across investigations, and no per-provider rate limiting.
  `rate_limited` is retried, not prevented.

## 10. What would change if workload increased tenfold?

This has not been load-tested; these are expectations from the design, in the order they would bite:

1. **Provider limits and cost** grow linearly. Without per-provider concurrency limits, ten times
   the parallel specialists would hit rate limits and turn into retries. First change: a token
   bucket per provider in the gateway, plus queueing in front of it.
2. **Workers** scale horizontally as they are (`SKIP LOCKED`). Each runs one graph at a time;
   specialist parallelism is within a job.
3. **PostgreSQL write volume.** Checkpoint blobs per super-step and trace events per call grow
   fastest, and there is no checkpoint retention job. Add retention and partition `trace_events`
   by time.
4. **Connections.** Each worker and the API hold pools; add PgBouncer.
5. **Dashboard polling** becomes visible load; move to server-sent events.
6. **Retrieval** is not a concern at this corpus size; HNSW and FTS scale well past it.

## 11. What would you remove to simplify the architecture?

* **The classifier hint.** It changes the plan prompt by about 74 tokens. Its benefit is unmeasured,
  and the investigation works without it. It brings a training pipeline, a model registry, MLX and two
  cloud adapters. I would keep the fine-tuning experiment as research, outside the runtime path,
  until variant D beats C in a live evaluation.
* **The Vertex adapter**, which can submit jobs but whose models the gateway cannot call.
* **The term-coverage reranker** from production paths. It is already off, but it is still wired as
  an option and made the outdated-document problem worse.
* **One of the five variants** after the live evaluation. The ablation should answer whether
  validation earns its call.

I would keep the deterministic analysers, grounding, the approval flow, durable checkpoints and the
single database: those carry the system's guarantees.

## 12. What would prevent this system from being deployed to a real enterprise today?

In rough order of severity:

1. **Identity.** Approver and executor are free-text names behind an optional shared token. There is
   no authentication, roles or separation of duties (threat model T12).
2. **No real side effects.** Execution is simulated. Real refunds need a provider integration with
   idempotency keys, reconciliation of timeouts, and limits.
3. **No live quality evidence.** The model-driven path has never been evaluated with real models
   here, and all data is synthetic.
4. **Single tenant, unauthenticated dashboard**, and no per-tenant isolation of documents or incidents.
5. **Data governance.** Redaction is pattern-based. There is no retention policy, no deletion path
   and no record of what was sent to which model provider.
6. **Operations.** No SLOs, alerting or on-call runbooks for Atlas itself, no checkpoint retention,
   one PostgreSQL instance without a documented HA or backup plan.
7. **Injection defence** limits what an injection can *do*, but it cannot stop a cited and plausible
   wrong interpretation; human review of the report remains necessary.

None of these is hidden in the repository: they are listed in the threat model, the README
limitations and the [audit](PRINCIPAL_ENGINEERING_AUDIT.md).
