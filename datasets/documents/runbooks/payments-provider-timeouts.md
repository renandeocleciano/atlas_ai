---
title: Runbook - Card provider timeouts (AcmePay)
doc_type: runbook
service: payments-api
version: 3
owner: payments-platform
---

# Runbook: card provider timeouts

## When to use

Use this runbook when `provider.timeout` errors for AcmePay rise above baseline, or when the
`acmepay.charge` span p99 exceeds 10 seconds.

## What a timeout means

A client-side timeout does **not** mean the charge failed. AcmePay may have received and processed
the request; only the response was lost. The payment outcome is **unknown** until it is confirmed by
one of: the idempotent retry response, the status endpoint (`GET /v2/charges?idempotency_key=`), or
the `payment.captured` webhook.

## Safe retry procedure

1. Retry only with the **same `Idempotency-Key`** as the original request. AcmePay deduplicates
   requests that share a key for 24 hours and returns the original result.
2. Never generate a new idempotency key for a retry of the same logical charge. A new key is a new
   charge from the provider's point of view.
3. Cap retries at 2 with exponential backoff; beyond that, mark the payment `pending_confirmation`
   and let the webhook settle it.

## Diagnosing duplicate charges

- Group payment attempts by `order_id`. More than one `captured` attempt with **different provider
  references** for the same order is a duplicate capture.
- Compare the `idempotency_key` of each attempt. Different keys for one order point to a client
  retry bug rather than a provider fault.
- Check the ledger: the `customer_payments` account should be credited once per order.

## Remediation

- Duplicate captures must be refunded. Refunds move money and **require approval** from the
  payments on-call lead. Refund only the duplicate capture, never the original.
- Fix forward: restore idempotency key propagation in the retry path before re-enabling retries.
