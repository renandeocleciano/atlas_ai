# Live model evaluation

**Status: designed, implemented and dry-run tested. Not yet executed with live models.** This
environment has no OpenAI or Gemini API keys, and the brief requires explicit permission before
paid calls. This document has no live result. When the evaluation runs, its records go to
`experiments/multi_agent/results/` and its table to [RESULTS.md](RESULTS.md); nothing here will be
edited by hand to report it.

The deterministic demo-mode evaluation in RESULTS.md (`eval_investigation_695fee…`, every score 1.00)
tests the plumbing: workflow, persistence, grounding and the evaluator. Its hypotheses come from rule
policies written alongside the scenarios, so it says nothing about how well a model reasons. The
live evaluation is what answers that question.

## 1. Question

Is the multi-agent workflow worth its extra calls and complexity compared with a single agent that
has the same tools? Does retrieval help? Does the classifier hint help?

| Brief | Variant (`--variants`) | What it is |
|---|---|---|
| A | `single_agent` | One tool-using agent, no document search |
| B | `single_agent_rag` | One tool-using agent, document search allowed |
| C | `multi_agent_rag` | Supervisor, specialists, consolidation, cross-family validation, retrieval |
| D | `multi_agent_rag_classifier` | C plus the incident classifier's hint in the plan |
| ablation | `multi_agent_no_validation` | C without the validation step |

All variants use the same tools, the same evidence registry, the same grounding (an uncited or
unknown citation is rejected) and the same report builder. They differ only in orchestration. The
single agent's facts are grounded and marked `model_asserted`, and never create remediation actions
(see the audit, finding F-02).

## 2. Scenarios and metrics

Four synthetic incidents (`datasets/incidents`, `incidents-v1`): a duplicate payment after a
timeout retry, a subscription cancellation applied out of order, checkout database lock contention
during a flash sale, and provider latency with *no* duplicate charge (a negative control: the right
answer does not include a refund).
Each has a labelled root cause, required facts, forbidden claims and expected actions.

Per run: root-cause correct, required-fact recall, forbidden claims made, citation validity,
unsupported claims rejected by grounding, action precision and recall, completion, model calls,
tokens, latency and cost. The cost comes from the `model_calls` table, priced at the gateway's
dated price list. A call with no known price is counted as `unknown`, never as zero.

## 3. Design choices

* **Repeats and interleaving.** The default is 3 repeats. The order is repeat → scenario → variant,
  so a provider slowdown or outage hits every variant rather than one. If the budget runs out
  midway, every variant has the same number of completed repeats, and the record carries
  `stopped_early`.
* **Prompt version.** A hash of the prompt and contract modules, recorded with every run, so results
  from different prompts are never pooled.
* **Fixed routing.** gpt-5-mini for planning and interpretation; gemini-2.5-flash for validation, on
  purpose a different model family; no fallback for the single agent or the validator, so a variant
  never silently changes model. The routing table is recorded in the run. `--routing-file` swaps it
  for a controlled comparison.
* **Bounded retries.** `--max-retries` (default 2) sets the gateway's attempt limit for the run.
* **Small sample.** Four scenarios × 3 repeats is 12 investigations per variant. That is enough to
  see large differences and variance between repeats, not small ones. The report will say so.

## 4. Budget controls

Every limit is enforced in code and covered by unit tests (`tests/unit/test_evaluation.py`):

| Control | Flag | Default via `make evaluate-live` | Behaviour |
|---|---|---|---|
| Model-call ceiling | `--max-requests` | 400 | Each investigation's budget is capped at what remains; stops when spent |
| Token ceiling | `--max-tokens` | 1,500,000 | Same |
| Cost ceiling | `--max-cost` | $3.00 | Same; unpriced calls are counted separately |
| Per-investigation budget | `ATLAS_MAX_COST_USD`, `ATLAS_MAX_MODEL_CALLS` | $1.00, 40 calls | The workflow stops and records a `budget` trace event |
| Timeout | `--timeout-s` | 300 s | Per investigation |
| Confirmation | `--confirm-cost` | required | Without it the command prints the plan and exits |

In live mode, all three evaluation-wide ceilings are mandatory. A credentials preflight checks that
every routed provider has a key before any call is made. Run here, it exits and lists the tasks
whose provider is missing.

## 5. Dry run (free)

`make evaluate-live-plan` runs the real workflow for every variant and scenario. Each provider is
replaced by an `EstimatingProvider` that makes no network call but uses the live routing table and
price list. Input tokens are estimated as prompt characters / 4. Output tokens are taken at each
request's `max_output_tokens`, an upper bound. The single agent follows a scripted three-step policy:
two tool calls, then an answer.

Plan `experiments/multi_agent/plans/plan-20261202T042114.json` (prompt version `98096edd1968`, 3
repeats, commit `b252ceb`). A clean clone at the same commit produced an identical plan: 300 calls,
$1.2832.

| Variant | Calls / investigation | Input tokens / investigation | Output cap / investigation | Estimated cost (12 investigations) |
|---|---|---|---|---|
| A `single_agent` | 4 | 12,655 | 10,800 | $0.30 |
| B `single_agent_rag` | 4 | 13,666 | 10,800 | $0.30 |
| C `multi_agent_rag` | 6 | 8,031 | 8,750 | $0.24 |
| D `multi_agent_rag_classifier` | 6 | 8,104 | 8,750 | $0.24 |
| ablation `multi_agent_no_validation` | 5 | 6,737 | 7,550 | $0.20 |
| **Total** | 300 calls | | | **$1.28** estimated; $60 worst case (60 × $1 budget) |

The plan depends on retrieval results. With them, the number of supervisor rounds changes. Before
chunk IDs were made deterministic, a clean clone produced a different plan (318 calls, $1.34) from
the same code. The earlier plan (`plan-20261202T035834.json`, prompt version `0b8a795719ed`) is kept
for the record.

Not modelled: retries, JSON repair attempts, fallbacks, and any extra rounds or tool steps a live
model chooses. Real cost could be higher than the estimate. The $3 evaluation ceiling is the hard
limit, not the estimate.

One result from the dry run is worth noting before any live data: the multi-agent variants send
fewer input tokens per investigation than the single agent. Each specialist sees a narrow slice of
evidence. The single agent's context grows with every tool result it reads.

## 6. How to run it

```bash
# 1. Free: check what would run and what it would cost.
make evaluate-live-plan

# 2. Paid: needs OPENAI_API_KEY and GEMINI_API_KEY in .env. Bounded by the ceilings above.
make evaluate-live                   # = atlas eval-investigations --repeats 3 --max-requests 400 \
                                     #   --max-tokens 1500000 --max-cost 3.00 --timeout-s 300 --confirm-cost
# Override: make evaluate-live LIVE_MAX_COST=1.50 LIVE_REPEATS=2

# 3. Regenerate the results page.
uv run atlas eval-report
```

Or on GitHub: the `live-eval` workflow (manual trigger only) runs the dry run by default; un-tick
"dry run" for the paid run, which uses repository secrets.

## 7. Blocker

| Blocker | Effect | Needed to unblock |
|---|---|---|
| No API keys in this environment; the brief requires permission for paid calls | Sections A–D have no live measurement | The owner adds keys to `.env` and approves about $1.30 expected / $3.00 hard ceiling |

Until then, the claims this repository makes about multi-agent versus single-agent quality are
design arguments ([ADR 0007](../adr/0007-when-multi-agent-is-justified.md)), not measurements.
