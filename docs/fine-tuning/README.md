# Fine-tuning: incident classification

## Why this task, and only this task

The task is classifying an incident description into one of eight categories (`DUPLICATE_CAPTURE`,
`PAYMENT_TIMEOUT`, `RETRY_STORM`, `EVENT_ORDERING_FAILURE`, `LEDGER_MISMATCH`,
`DATABASE_CONTENTION`, `EXTERNAL_PROVIDER_FAILURE`, `UNKNOWN`), plus severity and a
`needs_more_evidence` flag. It suits fine-tuning for these reasons:

* The output is narrow and fixed (a strict JSON schema), so a small model can learn the format.
* It runs on every investigation, so a cheap, fast classifier matters more than a strong general one.
* The correct answer depends on vocabulary and conventions, not on facts that change. Facts and
  procedures stay in RAG ([ADR 0004](../adr/0004-separate-retrieval-and-fine-tuning.md)).

The classifier only routes. It feeds the supervisor's plan in the `multi_agent_rag_classifier` variant
and never produces facts.

## Dataset (`incident-classification-v1`)

`atlas ft-dataset` generates the dataset deterministically (seed `20261202`) and validates it. Each
example records its template family, difficulty kind and generator version.

| Split | Examples | Families |
|---|---|---|
| train | 649 | families 1–3 of each category |
| valid | 224 | family 4 |
| test | 224 | family 5 |

* **Group split by template family.** A random split would put paraphrases of the same template on
  both sides, and test accuracy would measure memorisation. Every test phrasing comes from a family
  the model never saw.
* **Difficulty kinds:**
  * *clean*
  * *ambiguous*: a second category's signal is present
  * *misleading*: a prominent but irrelevant signal
  * *partial*: truncated, so `needs_more_evidence=true` while the category is kept
  * *ood*: out of scope, so the label is `UNKNOWN`
* **Validation** (`fine_tuning/validate.py`) fails generation on any of these:
  * cross-split exact or near-duplicates (character 5-gram Jaccard ≥ 0.85);
  * a family appearing in two splits;
  * a category missing from a split;
  * similarity ≥ 0.5 to any investigation evaluation scenario, which keeps the classifier from
    leaking into the investigation evaluation;
  * PII-like patterns.
* The first generator failed validation three times, and each failure was a real problem:
  * a category had no test examples;
  * partial examples were drawn from a template pool shared across splits;
  * out-of-scope families were too similar to each other.

The JSONL splits and `manifest.json` (with SHA-256 checksums) are committed because they are small and
deterministic. Provider-specific exports (`exports/`) are regenerated and ignored.

## Backends compared

| Backend | What it is | Cost |
|---|---|---|
| `tfidf` | TF-IDF (word 1–2-grams) + logistic regression on train | free |
| `mlx-base-zero-shot` | Qwen2.5-0.5B-Instruct 4-bit, category definitions in the prompt | free, local |
| `mlx-base-few-shot` | the same model plus one train example per category | free, local |
| `mlx-lora` | the same model with a LoRA adapter, short system prompt | free, local |
| `llm-zero-shot` / `llm-few-shot` | API model (default `openai:gpt-5-mini`) | paid, `--confirm-cost` |
| `llm-finetuned` | OpenAI fine-tuned model from the registry | paid |

All LLM backends use greedy decoding and the same output schema, validated by the gateway. An invalid
output counts as wrong and is reported separately as the valid-output rate.

## Local LoRA (MLX)

```bash
make ft-train-local     # uv sync --extra finetune-local; atlas ft-train-local
make ft-eval-local      # tfidf vs base zero/few-shot vs LoRA on the test split
```

* Defaults: 400 iterations, batch 4, LoRA on the last 8 layers (rank 8), learning rate 1e-4, prompt
  tokens masked from the loss, validation every 50 iterations with a checkpoint saved each time.
* **Checkpoint selection uses validation loss**, never test results. Training loss reaches ~0 well
  before 400 iterations while validation loss turns upward, a textbook overfit on 649 templated
  examples. The adapter with the lowest validation loss becomes `adapters.safetensors`, and the last
  checkpoint is kept as `adapters_last.safetensors`.
* Each run is a registry entry (`model_registry`) recording status, base model, dataset version, the
  parsed loss curves, the selected checkpoint and any environment override. Adapters are written under
  `artifacts/models/` and are not committed.

### Known issue: MLX on M5 / macOS 26.0

On an Apple M5 with macOS 26.0 (25A8353), MLX 0.32 selects neural-accelerator ("NAX") matmul kernels.
Metal fails to compile them (`affine_qmm_t_nax_splitk_...`), and the process aborts on the first
quantised matmul of realistic shape. Tiny test shapes do not reach those kernels, so the first probe
passed even though the model would fail.

`model_gateway/providers/mlx_env.py` runs a subprocess probe with model-like shapes. If the probe fails,
it sets `MLX_METAL_GPU_ARCH=applegpu_g16s`, the previous kernel family, before `mlx` is imported. A
value you set yourself is respected. The override is recorded in each training run's metadata. With
the override, training and inference work; without it, they crash.

## Cloud fine-tuning (implemented, not run)

```bash
atlas ft-submit --provider openai --confirm-cost      # base gpt-4.1-mini-2025-04-14, 3 epochs
atlas ft-submit --provider vertex --train-gcs-uri gs://... --confirm-cost
atlas ft-status                                       # poll jobs, update the registry
```

* Before submitting, both commands print an estimate of the training tokens and require
  `--confirm-cost`.
* **OpenAI:** fine-tuning is closed to new organisations. Existing eligible organisations can train
  `gpt-4.1` family snapshots. When a job succeeds, `ft-status` registers the model as usable, and
  `ATLAS_CLASSIFIER_BACKEND=llm-finetuned` picks it up.
* **Vertex AI:** supervised tuning for Gemini needs a GCP project and a `gs://` dataset. Atlas submits
  and polls the job, but inference against a tuned Vertex endpoint is **not** wired into the gateway.

Neither has been run in this repository, so the evaluation reports no fine-tuned API model.

## Results

Generated from persisted runs: [RESULTS.md → Incident classifier](../evaluations/RESULTS.md#incident-classifier).
