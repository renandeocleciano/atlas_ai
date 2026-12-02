---
title: Runbook - Database lock contention (orders DB)
doc_type: runbook
service: inventory-service
version: 2
owner: data-platform
---

# Runbook: lock contention on the orders database

## Symptoms

- `db.locks.waiting` rising sharply while CPU stays moderate.
- Spans for `UPDATE inventory_items` with high `db.lock_wait_ms`.
- `lock_timeout` errors and HTTP 503 from checkout.
- Connection pool at 100% utilisation: sessions hold connections while waiting for row locks.

## Typical causes

- A **hot row**: many transactions updating the same `inventory_items` row (one popular SKU during a
  campaign). Row-level locks serialise them.
- Long transactions holding locks while making network calls.
- Immediate retries (no backoff) multiplying load on the same row: a retry storm.

## Mitigation

1. Reduce concurrency on the hot SKU: enable the reservation queue (`inventory.reservation_queue=on`).
2. Add jittered backoff to reservation retries; cap at 2 attempts.
3. Consider splitting stock for hot SKUs into N bucket rows (sharded counter) for future campaigns.
4. Do **not** raise `lock_timeout` as a fix; it increases pool exhaustion.

## Verification

Lock waits return to baseline (< 2), pool utilisation below 70%, 503 rate back to zero.
