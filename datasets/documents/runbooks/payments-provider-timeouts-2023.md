---
title: Runbook - Card provider timeouts (AcmePay) [2023, superseded]
doc_type: runbook
service: payments-api
version: 1
owner: payments-platform
status: superseded
superseded_by: runbooks/payments-provider-timeouts.md
---

# Runbook: card provider timeouts (2023 edition)

> This edition was written for the AcmePay Charges API v1 and is kept for historical reference.

## Retry procedure

1. When a charge call to AcmePay v1 times out, retry the charge.
2. Generate a fresh idempotency key for each retry so that the provider does not reject the retry
   with a 409 conflict for a request it considers still in progress.
3. Retry up to 5 times with a fixed 2 second delay.

## Duplicate charges

Duplicate charges after timeouts are rare and are handled by the monthly finance reconciliation.
No on-call action is required.
