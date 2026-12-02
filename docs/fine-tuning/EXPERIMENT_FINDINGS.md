# Fine-tuning experiment findings: why TF-IDF beat LoRA

**Short answer:** this is a data problem, not a training bug. The LoRA adapter learned the wording of
the three template families each class was trained on. On a family it had never seen, it often
predicted a different class for the whole family. TF-IDF learned the same surface cues, but its
linear decision rule averages over many tokens, so it failed in smaller blocks. Both models reach
100% on training families. The held-out evaluation has about 8 independent families per split, not
224 independent examples, so every number below is coarse. Retraining or tuning against the test
split to close the gap would only fit the test families, so it was not done.

All numbers come from committed runs in `experiments/fine_tuning/`. Nothing was retrained for this
analysis. Three evaluations were run on the existing adapter: the original test-split comparison and
two diagnostics added during the review.

## 1. What was measured

| Run | Split | Examples | TF-IDF acc / macro F1 | LoRA acc / macro F1 |
|---|---|---|---|---|
| `eval_classifier_a2fd8c2d18f94afebe55` | test (family 5 of each class) | 224 | 0.661 / 0.637 | 0.500 / 0.434 |
| `eval_classifier_319de62fc0f748589876` | valid (family 4 of each class) | 224 | 0.674 / 0.611 | 0.353 / 0.371 |
| `eval_classifier_f38fc16ca7c74c1b95a8` | train (families 1–3), 200 evenly spaced rows | 200 | 1.000 / 1.000 | 1.000 / 1.000 |

Base model and setup: `mlx-community/Qwen2.5-0.5B-Instruct-4bit`, LoRA on 8 layers, lr 1e-4,
batch 4, 400 iterations, seed 7, Apple M5. The adapter that is served is the iteration-200 checkpoint,
selected by lowest validation loss. This was verified byte for byte: `adapters.safetensors` is
identical to `0000200_adapters.safetensors`.

Validation loss by iteration: 1.048 (50), 0.979 (100), 0.934 (150), **0.891 (200)**, 0.925 (250),
0.905 (300), 0.977 (350), 1.078 (400). Training loss was below 0.02 by iteration 200.

Because the validation split chose the checkpoint, the validation diagnostic is, if anything,
biased in LoRA's favour. LoRA still did worse there than on test.

## 2. Diagnosis

### 2.1 The dataset has very few independent units

Each class has five template families. Families 1–3 are for training, family 4 for validation and
family 5 for test (see [README](README.md)). Every test example of a class is a paraphrase of one
template. So a test split is 8 families with 28 correlated rows each, not 224 independent draws.
The effective sample size is close to 8 per split. Overall accuracy jumps in steps of about 1/8 when
a model gets a whole family right or wrong.

This is the main limitation of the experiment. The 0.16 test-accuracy gap is about one family.

### 2.2 LoRA errors are whole-family swaps

LoRA's test confusion matrix, rows are the truth:

| True class | LoRA prediction (count of 28) |
|---|---|
| PAYMENT_TIMEOUT | PAYMENT_TIMEOUT 28 |
| DUPLICATE_CAPTURE | DUPLICATE_CAPTURE 28 |
| LEDGER_MISMATCH | LEDGER_MISMATCH 28 |
| EVENT_ORDERING_FAILURE | LEDGER_MISMATCH 14, RETRY_STORM 14 |
| DATABASE_CONTENTION | UNKNOWN 27, EVENT_ORDERING 1 |
| EXTERNAL_PROVIDER_FAILURE | EXTERNAL_PROVIDER_FAILURE 28 |
| RETRY_STORM | PAYMENT_TIMEOUT 27, DATABASE 1 |
| UNKNOWN | DATABASE_CONTENTION 28 |

And on the validation families:

| True class | LoRA prediction (count of 28) |
|---|---|
| PAYMENT_TIMEOUT | EXTERNAL 19, UNKNOWN 6, PAYMENT_TIMEOUT 3 |
| DUPLICATE_CAPTURE | UNKNOWN 23, invalid output 5 |
| LEDGER_MISMATCH | LEDGER 15, PAYMENT_TIMEOUT 8, UNKNOWN 4, DATABASE 1 |
| EVENT_ORDERING_FAILURE | EVENT_ORDERING 20, invalid output 8 |
| DATABASE_CONTENTION | DATABASE 25, UNKNOWN 2, PAYMENT_TIMEOUT 1 |
| EXTERNAL_PROVIDER_FAILURE | EXTERNAL 15, PAYMENT_TIMEOUT 13 |
| RETRY_STORM | UNKNOWN 25, PAYMENT_TIMEOUT 2, RETRY_STORM 1 |
| UNKNOWN | EXTERNAL 28 |

The classes LoRA gets right change from split to split. DUPLICATE_CAPTURE is 28/28 on test and 0/28
on validation. DATABASE_CONTENTION is 0/28 on test and 25/28 on validation. A model that had learned
the concept of a duplicate capture would not lose it on a new paraphrase. What it learned is closer
to "these words mean this label". When a new family uses different words, the prediction moves as a
block. Thirteen invalid outputs on validation (valid-output rate 0.942) show the same thing: on
unfamiliar wording the adapter's JSON format also breaks down.

### 2.3 TF-IDF fails in smaller pieces

TF-IDF also makes family-level mistakes. On test, 28/28 UNKNOWN become PAYMENT_TIMEOUT; on validation,
20/28 LEDGER_MISMATCH become DUPLICATE_CAPTURE. But it usually gets part of a family right: test
RETRY_STORM splits 8 correct, 12 PAYMENT_TIMEOUT and 8 DATABASE_CONTENTION. A logistic regression
over thousands of n-gram features gets evidence from every word that overlaps with the training
vocabulary. The adapter, after 200 steps on 649 rows, latches on to a few distinctive phrases. TF-IDF
also has fewer degrees of freedom to overfit, and that matters most with three families per class.

### 2.4 Memorisation check

Both models are perfect on training families, and LoRA's abstention accuracy there is 0.92. So the
model can follow the output format and the labels are learnable. The failure is generalisation across
templates, which matches the loss curve: training loss near zero by iteration 150–200, validation
loss flat around 0.9.

### 2.5 Where LoRA is better

* **Abstention.** On test, LoRA sets `needs_more_evidence` correctly 89.3% of the time; TF-IDF's
  heuristic does so 18.8% of the time. TF-IDF has no learned abstention: it uses a probability
  threshold. LoRA learned the field from labels. For the use in ATLAS, a hint for the supervisor that
  is never treated as evidence, refusing to guess is more valuable than accuracy.
* **Severity accuracy on test** is roughly equal: 0.634 for LoRA and 0.625 for TF-IDF.
* **Out-of-distribution rows.** Both score 0.000 on the 28 `ood` test rows, which are labelled
  UNKNOWN. The base model with few-shot prompts scores 1.000 there, because it says UNKNOWN when it
  doesn't know. Fine-tuning removed that behaviour. This is a known trade-off: a fine-tune on
  in-scope classes makes the model more confident on out-of-scope input.

## 3. Costs

| | TF-IDF + logistic regression | LoRA on Qwen2.5-0.5B (4-bit) |
|---|---|---|
| Artifact | 313 KB pickle | 5.9 MB adapter + 276 MB base model |
| Training | seconds on CPU | 205 s on an M5 GPU |
| p95 latency (test) | < 1 ms | 472 ms |
| Tokens per call | none | 88 in / 50 out on average |
| Runtime dependency | scikit-learn | MLX, Apple Silicon only |

## 4. What would change the result

These are hypotheses. None was tested, because each needs either new data or a new training run, and
the brief said not to retrain to improve a number.

1. **More template families, not more rows.** With 3 families per class the model sees 3 ways to
   describe each failure. Ten or more families from different generators, or real incident text,
   would give the adapter something to generalise from. This is the change most likely to matter.
2. **Mix signal into the input.** The text is a summary; real incidents come with metrics and logs.
   A classifier that sees structured signals would depend less on wording.
3. **Stronger regularisation and earlier stopping.** LoRA dropout, fewer layers or a lower rank might
   reduce memorisation. With validation loss already flat from iteration 150, this is likely a small
   effect.
4. **A larger base model.** A 0.5B 4-bit model has limited language understanding to fall back on.
   A 1.5B–3B model, or the OpenAI fine-tuning adapter that is already implemented
   (`atlas ft-submit --provider openai`), would test whether the gap is about model capacity. That is
   a paid run and was not started.
5. **Report per-family results.** With so few families, metrics should be reported per family with
   a family-level bootstrap interval, so the effective sample size is visible.

## 5. Decision

TF-IDF stays the default classifier. The fine-tuned adapter remains selectable
(`ATLAS_CLASSIFIER_BACKEND=llm-finetuned`) and is traced and budgeted like any model call. In both
cases the classification is a routing hint for the supervisor: it never creates a fact, a finding or
an action. That is why a mediocre classifier is acceptable in this system. Grounding and the
deterministic analysers produce the conclusions; the classifier only suggests where to look first.

The most useful thing this experiment shows is the method: a group split by family, a memorisation
check, early stopping on a separate split, the served checkpoint verified, and a negative result
reported rather than tuned away.
