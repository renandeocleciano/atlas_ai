# ADR 0004: Retrieval and fine-tuning solve different problems and stay separate

Status: accepted · 2026-12

## Context

Two ways to give a model "knowledge": retrieve documents at query time (RAG) or train it (fine-tune).
Runbooks, contracts and postmortems change, have versions, and must be cited. Incident
classification is a fixed, narrow task with a stable label space, called on every investigation.

## Decision

* **RAG for knowledge.** Operational documents are retrieved (hybrid search), cited with chunk IDs,
  and versioned. Facts in reports never come from model weights.
* **Fine-tuning for behaviour on a narrow task.** Only the incident classifier is fine-tuned: a
  fixed output schema, a closed label set, and measurable accuracy. Its output is advisory input to
  planning, never evidence.
* The two pipelines share nothing: separate datasets (`datasets/documents` vs
  `datasets/fine_tuning`), separate evaluations (`eval-rag` vs `eval-classifier`), and the
  classifier is swappable behind the `IncidentClassifier` port with a reported active backend.

## Alternatives

* **Fine-tune on runbooks.** Knowledge would go stale silently, could not be cited, and updating a
  runbook would require retraining.
* **RAG for classification (retrieve similar past incidents).** Viable, but adds retrieval latency to
  every investigation for a task a small tuned model or TF-IDF handles in milliseconds.
* **No classifier.** The supervisor can plan without it; the `multi_agent_rag` vs
  `multi_agent_rag_classifier` experiment measures whether it helps.

## Consequences

* Document updates take effect on re-ingestion, no retraining.
* The classifier can be evaluated in isolation on a held-out split and compared against a TF-IDF
  baseline, zero-shot and few-shot prompting.
* A wrong classification cannot become a fact: grounding rules require observational evidence.

## Trade-offs

Maintaining two pipelines costs more than one. We accept it because conflating them would make both
harder to evaluate and would put unciteable model memory into financial incident reports.
