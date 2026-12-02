# Observability

Everything works without any external service. Three layers, from most to least detailed:

## 1. Investigation trace (always on, in PostgreSQL)

Every investigation writes ordered `trace_events` (`seq` per investigation), which is what the
dashboard's workflow graph, timeline and trace explorer read:

| Event | Recorded fields |
|---|---|
| `node_started` / `node_completed` / `node_failed` | node, agent, duration, error |
| `model_call` (one per **attempt**, including retries and the repair attempt) | provider, model, status, attempt, input/output tokens, estimated cost, latency, `fallback_from`, prompt size in characters |
| `tool_call` | tool, validated arguments, status (`ok` / `rejected` / `error`), evidence IDs returned, truncation |
| `retrieval` | query, result chunk IDs, scores, ranks, latency |
| `grounding` | claims accepted and rejected by grounding / critique, with the reason |
| `budget` | a model call refused because a limit was reached: reason, task, usage and limits at that moment |
| `state_transition` | investigation status changes (queued, running, completed, cancelled, ...) |
| `retry` | job attempt, `resumed_from_checkpoint` |

Usage totals (calls, tokens, cost) per investigation and per node are aggregated from these rows
(`/api/v1/overview`, `/api/v1/investigations/{id}/metrics`). **Prompt and completion text are not
stored**, only sizes. Cost is `null` when a model has no entry in `config/model_pricing.json`.

## 2. Structured logs

`structlog` JSON to stdout. Every line carries `correlation_id` (from the `X-Correlation-ID` request
header or generated, returned in the response) and, inside the worker, `investigation_id`. All values
pass through redaction (API-key shapes, card numbers, emails, bearer tokens, keys named like
secrets). The API logs method, path, status and duration for every request.

## 3. OpenTelemetry spans

Spans are always created; they are exported only when `OTEL_EXPORTER_OTLP_ENDPOINT` is set
(OTLP/HTTP). Instrumented: HTTP requests (API middleware), each job run (worker), each graph node,
and each model call attempt (provider, model, tokens, outcome as attributes).

```bash
# Local Jaeger
docker run --rm -p 16686:16686 -p 4318:4318 jaegertracing/all-in-one:latest
export OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4318
```

### Optional: Langfuse

Langfuse accepts OTLP/HTTP. Point the exporter at its OTel endpoint and pass the project keys as
OTLP headers (read by the OpenTelemetry exporter from the standard environment variable):

```bash
export OTEL_EXPORTER_OTLP_ENDPOINT=https://cloud.langfuse.com/api/public/otel
export OTEL_EXPORTER_OTLP_HEADERS="Authorization=Basic $(printf '%s' "$LANGFUSE_PUBLIC_KEY:$LANGFUSE_SECRET_KEY" | base64)"
```

Status: the exporter path is standard OTLP and is exercised locally only through span creation;
the Langfuse integration has **not** been verified against a Langfuse instance in this repository.

## Failure and retry signals

* Model retries: multiple `model_call` events with the same node and increasing `attempt`.
* Fallbacks: `model_call.fallback_from` set; logged as `model_fallback_used`.
* Job retries / resumes: `retry` events; `investigation_jobs.attempts`.
* Rejected tool calls (permission or validation): `tool_call` with status `rejected`.
