---
title: Postmortem 2025-11 - Black Friday checkout slowdown
doc_type: postmortem
service: inventory-service
version: 1
owner: inventory
---

# Postmortem: Black Friday checkout slowdown (Nov 2025)

## Summary

A doorbuster SKU produced a hot row in `inventory_items`. Lock waits exhausted the connection pool;
immediate retries tripled the write rate on the hot row. Checkout returned 503 for 11 minutes.

## Action items

- Reservation queue for hot SKUs (done).
- Backoff with jitter on reservation retries (**not done**, deprioritised).
