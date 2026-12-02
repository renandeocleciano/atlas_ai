---
title: Postmortem 2025-06 - Duplicate refunds after webhook redelivery
doc_type: postmortem
service: payments-webhooks
version: 1
owner: payments-platform
---

# Postmortem: duplicate refunds after webhook redelivery (June 2025)

## Summary

AcmePay redelivered `refund.succeeded` webhooks during an outage on their side. Our webhook handler
did not deduplicate by `provider_ref`, so 31 refunds were recorded twice in the ledger (no money
moved twice; ledger only).

## Root cause

Missing idempotency on webhook consumption.

## Lessons

- Every consumer of at-least-once deliveries must be idempotent.
- Ledger reconciliation against provider settlement files should run daily.
