---
title: Runbook - Subscription state reconciliation
doc_type: runbook
service: subscriptions-consumer
version: 1
owner: subscriptions
---

# Runbook: reconciling subscription read-model state

## When to use

When the billing reconciler reports a mismatch between billing and the subscriptions read model,
or a customer reports a status that contradicts their actions.

## Procedure

1. Load the subscription's event stream ordered by **aggregate version** (not by `event_ts`;
   producer clocks are not synchronised across services).
2. Recompute the expected state by folding events in version order.
3. Compare with the read model. If they differ, the read model is wrong.
4. Rebuild the single aggregate's projection from its event stream
   (`subscriptionsctl rebuild --aggregate <id>`). This is a state mutation and **requires approval**
   from the subscriptions on-call.
5. Check whether the customer was charged for a renewal that should not happen; refunds follow the
   payments refund policy.
