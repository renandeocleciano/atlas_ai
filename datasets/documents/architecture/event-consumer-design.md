---
title: Subscriptions event consumer design
doc_type: architecture
service: subscriptions-consumer
version: 3
owner: subscriptions
---

# Subscriptions event consumer

The consumer reads the subscriptions topic and maintains the subscription read model.

## Ordering

Ordering is guaranteed per partition by the broker, but producers for the same aggregate run in
different services (account-web, billing-scheduler). After a consumer group rebalance, a consumer
may observe a later version before an earlier one if producers published close together.

## Gap policy

`gap_policy` controls what happens when version N+2 arrives before N+1:

- `buffer` (default since v3.2): hold the event until N+1 arrives (max 30 s), then apply in order.
- `apply` (legacy): apply immediately. Unsafe: a later-arriving older event will overwrite newer
  state using last-write-wins.

Some deployments still run with `gap_policy=apply` pending migration.
