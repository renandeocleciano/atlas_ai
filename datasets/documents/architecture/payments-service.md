---
title: Payments service architecture
doc_type: architecture
service: payments-api
version: 5
owner: payments-platform
---

# Payments service architecture

## Charge flow

1. `POST /payments` creates a payment record (`created`) and generates an idempotency key, stored on
   the payment record.
2. The HTTP client wrapper calls AcmePay `POST /v2/charges` with a 30 s timeout.
3. On success the payment moves to `captured` and a capture journal is posted: debit
   `provider_clearing`, credit `customer_payments`.
4. Webhooks from AcmePay are processed by `payments-webhooks`, which posts capture journals for
   captures it has not seen.

## Retries

Retries are performed by the shared HTTP client retry wrapper. The idempotency key must be passed
through the wrapper unchanged; the wrapper must not build a fresh request object per attempt.

## Ledger

Double-entry. Every journal balances. Collected money per order is the net credit to
`customer_payments`.
