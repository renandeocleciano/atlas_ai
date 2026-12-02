# Demo script (3–5 minutes)

A script for a recorded walkthrough. No recording exists yet; this is the plan for one. Everything
shown runs locally in demo mode, with no API keys, and the script says so on camera: demo mode uses
rule policies instead of a model, so it demonstrates the system, not model quality.

**Before recording:** `make setup up migrate seed`, then `make api`, `make worker` and `make web` in
three terminals. Open <http://localhost:3000>. Use a large terminal font and a browser zoom of 125%.

---

### 0:00–0:30 · The problem (overview page)

> "Atlas investigates payment incidents. The rule it is built around is *evidence before autonomy*.
> Models can propose explanations, but facts come from code, every claim must cite evidence, and
> nothing that moves money happens without a named human and a deterministic re-check."

Show the overview page: incidents, recent investigations, evaluation summary.

### 0:30–1:30 · Start an investigation (Incidents → "Customers report being charged twice at checkout")

1. Open the incident. Point out that the raw data is logs, payments, ledger and events, not a summary.
2. **Start an investigation** → variant `multi_agent_rag` → **Start investigation**.
3. On the **Workflow** tab, watch the nodes complete: intake → plan → the telemetry, transaction and
   retrieval specialists in parallel → consolidate → validate → report.

> "The specialists run in parallel, each with its own read-only tools, scoped to this incident. The
> workflow is checkpointed in PostgreSQL after every step. If the worker dies, another one resumes
> from the checkpoint, and only the step that crashed runs again. There's a test for that."

### 1:30–2:30 · Report: facts, hypotheses, rejected claims (Report tab)

* **Confirmed facts**: computed by analysers, for example two captures on one order with different
  idempotency keys after a timeout, and the exact amounts.
* **Hypotheses**: the top one is `RETRY_WITHOUT_IDEMPOTENCY_KEY`. Click a citation to open the
  evidence it points to.
* **Rejected claims**: anything that cited unknown evidence or nothing at all.

> "The model never computes an amount. It proposes, cites, and the grounding step throws out anything
> it can't back with evidence."

Switch to the **Evidence** tab and filter by kind. Show the document chunks the retrieval specialist
cited. If a `[superseded]` chunk was retrieved, point at the label and explain: "An old runbook told operators to retry with a *new* idempotency
key, the very bug here. Retrieval ranks superseded guidance below current guidance and labels it."

### 2:30–3:30 · Approval and execution (Approvals tab)

1. A refund for the duplicate capture is waiting. Type a name in **Your name** and click **Approve**.
2. Click **Execute simulated action**. Execution re-checks the duplicate against current data before
   it records anything.
3. Optional: start a second investigation of the same incident, approve the same refund and execute.
   It is refused: "the same operation was already executed by approval …".

> "That refusal is a bug the review found. Execution used to be idempotent per approval, so two
> investigations of one incident could refund the same payment twice. It's now keyed by the payments
> being refunded, and a concurrency test runs two executions at once."

### 3:30–4:15 · Trace and cost (Trace tab)

Show model calls with tokens and cost (zero in demo mode), tool calls, and the budget. Mention
that every model call in live mode goes through one gateway with per-task routing, and the validator
is deliberately a different model family.

### 4:15–5:00 · What is measured and what isn't (Evaluations page, then the repository)

* Retrieval: superseded documents outranked the current one in 50% of challenge queries; 0% after
  status-aware ranking.
* Fine-tuning: a LoRA-tuned 0.5B model *lost* to TF-IDF (0.50 vs 0.66 accuracy). The repository
  explains why instead of hiding it.
* Not measured yet: multi-agent against single-agent with real models. The evaluation is built,
  bounded at $3, and dry-run tested. It needs API keys and permission to spend.

> "If you read one thing, read the audit in `docs/reviews`. It lists what was wrong, how each problem
> was found and what's still open."

---

**Fallback if something fails on camera:** `uv run atlas investigate inc_a_duplicate_payment
--variant multi_agent_rag --run` runs the same investigation in the terminal.
