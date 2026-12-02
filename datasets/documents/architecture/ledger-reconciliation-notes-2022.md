---
title: Ledger reconciliation notes (2022 architecture wiki)
doc_type: architecture
service: payments-api
version: 1
owner: finance-engineering
status: superseded
---

# Ledger reconciliation notes

## Settlement lag

The ledger is reconciled against provider settlement files once per night. Between a capture and the
nightly run, `customer_payments` can legitimately differ from provider captures. A ledger mismatch
younger than 24 hours is expected settlement lag and is not an incident.

## Manual adjustments

Finance engineers may post manual adjustment journals directly when the nightly run reports a
difference.
