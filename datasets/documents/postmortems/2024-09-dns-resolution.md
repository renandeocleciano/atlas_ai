---
title: Postmortem 2024-09 - DNS resolution failures to card provider
doc_type: postmortem
service: payments-api
version: 1
owner: sre
---

# Postmortem: DNS resolution failures (Sep 2024)

Intermittent `NXDOMAIN` for `api.acmepay.example` caused connection errors (not timeouts) for 6
minutes. Requests failed fast with `dns_error`; no charge reached the provider, so there were no
duplicates. Fixed by adding a secondary resolver.
