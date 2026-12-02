# Principal engineering notes

These are the judgment calls behind Atlas: what I chose, what I gave up, what broke, and what I would
check before trusting it with real money. The ADRs record individual decisions. This document is about
how they fit together, and about what the work revealed.

## 1. The core bet: models propose, code decides

LLMs are good at reading heterogeneous evidence and proposing explanations. They are bad at exact
arithmetic, consistent counting and resisting instructions hidden in data. Payments incidents need
both skills. So responsibilities are split by **who can be wrong at what cost**:

| Concern | Owner | Why |
|---|---|---|
| "Order 4115 was captured twice; excess 129.90" | deterministic analyser (`Decimal`) | A wrong number becomes a wrong refund |
| "Retries used fresh idempotency keys after deploy 2026.11.3" | model hypothesis, must cite evidence | Interpretation, which needs judgment |
| Which refunds to propose | code, from analyser output | The model cannot set an amount or a target |
| Whether to execute | a human, then a verifier that recomputes | Approval is not proof that the state is still the same |

This costs flexibility. A failure pattern the analysers do not model shows up as a hypothesis without
a supporting fact, never as an action. I accept that, because the alternative fails silently: a
fluent but wrong refund.

## 2. Trade-offs I made deliberately

* **PostgreSQL as queue, checkpoint store, vector store and search index.** One transactional system
  for a workload that, at incident volume, is dominated by model latency rather than throughput.
  This gives up a dedicated broker's latency and a vector database's scale. Neither is the
  bottleneck here, and both seams (job claimer, `DocumentStore`) stay narrow enough to swap.
* **An explicit graph, not an autonomous agent loop.** Control flow is code and models decide
  content. This is less impressive in a demo, but every path is enumerable, budgets are enforceable
  per node, and a crash resumes at a known super-step. The single-agent tool loop exists as a
  baseline so the comparison stays honest.
* **Multi-agent as a hypothesis.** The specialist split buys least-privilege tools and parallel
  evidence collection, at the price of about 6–7 model calls per investigation (demo runs averaged 6.5) against a single agent's loop of up to 6 steps. Whether
  it also buys *accuracy* is an empirical question that only the live matrix can answer
  ([ADR 0007](adr/0007-when-multi-agent-is-justified.md)). That matrix has not been run (§5).
* **Schema-first model I/O with `extra="forbid"`.** I first allowed extra fields, and a test showed
  that a malformed response could parse as a *valid empty* answer. Strict schemas make the failure
  loud and send it through repair, and then through graceful degradation.
* **Unknown cost is `null`, never `0`.** An unpriced model reporting `$0.00` would make the most
  expensive configuration look free. The UI and evaluations show "unknown".
* **Pinned models never fall back.** In evaluation, a silent fallback from model A to model B would
  attribute B's quality to A. Fallback is allowed for routing in production, where it is recorded,
  and is forbidden when a caller pins a model.
* **No configuration knob that does nothing.** I removed a `log_prompts` setting that nothing read.
  A switch that implies prompts could be logged, when the code never logs them, is a documentation
  bug that becomes a security assumption.

## 3. Reliability model

| Failure | Mechanism | Tested by |
|---|---|---|
| Worker dies mid-investigation | Lease + heartbeat; the job is reclaimed after expiry; LangGraph resumes from the last PostgreSQL checkpoint | `test_worker_crash_resumes_from_postgres_checkpoint`, lease-expiry test |
| Provider timeout / 5xx / 429 | Retries with jittered backoff per attempt, then a declared fallback; each attempt is traced | gateway unit tests with injected failures |
| Invalid model output | One repair attempt with the validation error, then the node degrades to facts only | workflow tests with `ProgrammableProvider` |
| Fabricated citation | Grounding drops the claim and records it as rejected | grounding tests |
| Runaway cost or loop | Per-investigation call, token, cost and wall-clock budgets; bounded rounds and steps; partial report on exhaustion | budget tests |
| Double execution of an approved refund, including across re-investigations of the same incident | Execution ledger keyed by operation target (insert-once), re-verification before execution | `test_same_refund_cannot_execute_twice_across_investigations`, `test_concurrent_execution_of_the_same_refund_runs_once` |
| Prompt injection in logs or documents | Detection, neutralisation, no write tools, grounding, human approval | injection tests over a seeded log line and a vendor document |

The crash-resume test taught me something. It originally asserted exact node-start counts (for
example, "plan ran twice"). Changing the production reranker changed which documents were retrieved
and therefore whether consolidation asked for a second round, and the test broke even though
recovery still worked. The rewritten assertion states the actual invariant: *only the crashed node
runs twice, and every node that completed before the crash runs exactly as often as it completed*.
Test the property, not the incidental trace.

## 4. What the evaluations showed (and what I changed)

All numbers: [evaluations/RESULTS.md](evaluations/RESULTS.md), generated from persisted runs.

* **The reranker made the headline metric better and the system worse.** The term-coverage reranker
  raised MRR (0.871 → 0.943), but it lowered Recall@5 (0.927 → 0.883) and promoted an
  instruction-flagged chunk into the top 5 for 12.5% of queries, against 0% for plain RRF. Agents
  consume the top k, not the top 1, and the flagged chunk is an attack surface. Production uses plain
  RRF. A single summary metric would have picked the wrong configuration.
* **Hybrid beats either side, but modestly here.** Recall@5 is 0.896 for lexical alone, 0.854 for
  vector alone and 0.927 for RRF. The vector side uses a *lexical hashing* embedder in demo mode, so
  this is a floor. The paraphrase category (0.74–0.85 Recall@5) is where a semantic model should help.
  That is a claim to test, not to assume.
* **Demo investigation scores are 1.0 and mean nothing about LLM quality.** The rule policies were
  written next to the scenarios. They prove that the pipeline, the evaluator and the failure paths
  work. The evaluator itself is tested against bad reports, so a 1.0 is not produced by a lenient
  scorer. Every demo result carries that caveat, and the dashboard shows it.
* **The LoRA run overfit on schedule.** Training loss went to ~0.000 while validation loss bottomed
  at iteration 200 (0.891) and rose to 1.078 by iteration 400. On 649 templated examples, that is
  expected. The fix is ordinary: validation-based checkpoint selection on held-out *families*. The
  test split was never used to pick anything.

* **Fine-tuning helped the small model, but did not beat the cheap baseline.** These results come from
  run `eval_classifier_a2fd8c2d18f94afebe55` on the 224 held-out test examples, all local and free:

  | Backend | Accuracy | Macro F1 |
  |---|---|---|
  | Qwen2.5-0.5B zero-shot | 0.232 | 0.154 |
  | Qwen2.5-0.5B few-shot | 0.397 | 0.303 |
  | Qwen2.5-0.5B + LoRA | 0.500 | 0.434 |
  | TF-IDF + logistic regression | 0.661 | 0.637 |

  LoRA also fixed the output format: zero-shot produced valid JSON 76.8% of the time, LoRA 100%. It cut
  the prompt from about 1,275 tokens (few-shot) to 88, and it scored 0.893 on `needs_more_evidence`
  against 0.188 for TF-IDF. That comparison is not like for like: TF-IDF does not learn the label. It
  flags low-confidence predictions with a probability-margin heuristic, and with probabilities spread
  over 8 classes it flags most inputs. A trained binary head is the fair baseline and is still to do. **The default classifier stays TF-IDF.**
  A 0.5B model fine-tuned on templated data does not earn its place on category accuracy.
* **The errors come in whole families, so the effective test size is 8, not 224.** The split is by
  template family, so each category's 28 test examples are paraphrases of *one* unseen family.
  Mistakes therefore arrive in blocks of 28:
  * LoRA got 4 categories 28/28 right and sent the other 4 almost entirely elsewhere. It labelled
    hot-row lock contention as `UNKNOWN` and untranslated checkout labels as `DATABASE_CONTENTION`.
    I checked the labels; the model is wrong.
  * TF-IDF sent all 28 out-of-scope examples to `PAYMENT_TIMEOUT`.

  The leakage-free split did what it should: it exposed that these models generalise across template
  families poorly. It also means per-class numbers rest on one family each. The honest next step is
  more families per category and cross-validation over families, not more epochs. I report the
  numbers as measured. I would not quote "50% accuracy" without that caveat.

## 5. Observed limitations, stated plainly

* **The central comparison is unmeasured.** Single-agent vs multi-agent with live models needs `make
  evaluate-live` (paid, needs my explicit approval). Until it runs, the repository does not claim
  multi-agent is better. It claims that the system is built so the question can be answered.
* **Cloud fine-tuning is implemented but has not been executed.** OpenAI fine-tuning is closed to new
  organisations, and Vertex needs a GCP project and a bucket. The adapters, the cost confirmation and
  the registry polling exist and are unit-tested at the boundary. Inference against a tuned Vertex
  endpoint is not wired.
* **Small synthetic data.** Four scenarios, 15 documents, 47 retrieval queries (32 + 15 challenge) and 224 classifier test
  examples. Confidence intervals would be wide. The value of these evaluations is catching
  regressions and wrong design choices (the reranker), not predicting production accuracy.
* **Analyser assumptions.** For example, one provider reference per real capture means a replayed
  idempotent request is not a duplicate. Getting that rule right was itself a bug that a test caught: the
  first version misjudged idempotent replays. Real payment providers have more variants than these analysers
  encode.
* **No identity.** The approver is a free-text name. Before production: OIDC, roles, four-eyes approval
  above a threshold, and an append-only audit log in a separate trust domain
  ([threat model](security/threat-model.md)).

## 6. Lessons learned building it

1. **Probe with the shapes you will actually run.** The MLX kernel failure on M5 / macOS 26.0 did not
   reproduce with toy matrices. My first probe passed, and real inference still crashed. The probe now
   uses the model's real projection shapes. The workaround is applied automatically only when the
   probe fails, and it is recorded in run metadata.
2. **Order of side effects matters with native libraries.** The environment override must be applied
   before the first `import mlx`. Applying it in the provider after `mlx_lm` was imported did nothing,
   silently.
3. **A parser that returns `None` should not report success.** The first training run "succeeded"
   with null losses because mlx-lm 0.32 changed its log format to a table. I fixed the parser,
   tested it against lines from the real log, marked that run `superseded` in the registry instead of
   deleting it, and retrained.
4. **Validators earn their keep on the first run.** The dataset validator rejected the first three
   generator versions for real reasons: a category missing from test, partial examples leaking
   templates across splits, and degenerate out-of-scope families. Without it, the classifier numbers
   would have been inflated and nobody would have noticed.
5. **Write docs against the code, not against memory.** While writing the observability doc I listed
   event types I *expected* (`budget_exhausted`, `cancelled`). The enum had different names, and one
   value (`budget`) was defined but never emitted, so budget exhaustion was only visible as a partial
   report and not in the trace. Writing the doc found a real observability gap. It is now fixed and
   covered by a test.
6. **Make honesty structural.** Numbers in the README link to a generated results file. Each run
   records its git commit, mode and environment. Demo results carry a caveat field that the renderer
   prints. Paid commands refuse to run without `--confirm-cost`. These mechanisms work better than
   good intentions.

## 7. Before I would run this against production data

1. Run the live matrix with repeats, and keep multi-agent only if it beats the single-agent baseline on
   root cause and unsupported-claim rate by more than run-to-run variance, at an acceptable cost.
2. Replace the hash embedder with a semantic model, and re-run the retrieval evaluation, including the
   flagged-in-top-5 metric.
3. Authentication, RBAC, four-eyes approval, tenant isolation (row-level security), and secrets from a
   manager rather than `.env`.
4. Retention for checkpoints and traces. Paginated trace APIs. Alerting on budget exhaustion and
   grounding-rejection rates as model-drift signals.
5. Shadow mode: run on real incidents, compare with what on-call engineers concluded, and only then
   enable approval requests.
