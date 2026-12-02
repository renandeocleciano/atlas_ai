---
title: AcmePay Charges API v2 - contract summary
doc_type: api_contract
service: payments-api
version: 2
owner: payments-platform
---

# AcmePay Charges API v2

## POST /v2/charges

Creates and captures a charge.

| Header | Required | Meaning |
|---|---|---|
| `Idempotency-Key` | yes | Unique per logical charge. Requests with the same key within 24 h return the original response without charging again. |

Responses: `201` captured, `402` declined, `409` key reused with a different body, `5xx` retryable.

### Timeouts

AcmePay's p99 processing time is 2 s under normal load. A client timeout leaves the charge state
unknown. Clients must retry with the same `Idempotency-Key` or query the status endpoint.

## GET /v2/charges?idempotency_key=...

Returns the charge created with the given key, if any. Safe to call repeatedly.

## Webhooks

`payment.captured` is sent for every capture, including captures whose synchronous response timed
out. Delivery is at-least-once; consumers must deduplicate by `provider_ref`.
