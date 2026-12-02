---
title: Inventory reservations design
doc_type: architecture
service: inventory-service
version: 2
owner: inventory
---

# Inventory reservations

A reservation decrements available stock with a single-row `UPDATE inventory_items SET reserved =
reserved + $1 WHERE sku = $2` inside the checkout transaction. All reservations for one SKU contend
for the same row lock. The service uses a 50-connection pool and `lock_timeout = 5s`.

On lock timeout the reservation is retried immediately up to 3 times (no backoff).
