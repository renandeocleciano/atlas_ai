# ADR 0003: Modular monolith first

Status: accepted · 2026-12

## Context

The system has clear internal components (domain rules, application services, agents, retrieval,
model gateway, infrastructure) but a single team, a single datastore and modest load. Microservices
would add network failure modes to a workflow whose main difficulty is already partial failure.

## Decision

One Python codebase (`packages/atlas`) deployed as three processes: API, worker(s), and the web app.
Boundaries are enforced in code, not by the network:

* layering checked in CI by import-linter (domain imports nothing; only composition roots import
  infrastructure; the application layer does not import frameworks or providers);
* ports (`application/ports.py`) for incident data, document search, tracing, classification;
* the worker and API share code but communicate only through PostgreSQL (queue + state).

## Alternatives

* **Microservices per agent / per capability.** Independent scaling and deploys, at the cost of
  distributed transactions, versioned APIs between our own components, and harder local setup.
* **Single process (API runs investigations inline).** Simplest, but long investigations would tie
  up request workers and die with them.

## Consequences

* Local setup is `make up migrate seed` plus three commands; the whole system is debuggable in one
  IDE session.
* Scaling is by adding worker processes (the queue supports concurrent claimers).
* A split, if needed, follows existing seams (e.g. the model gateway or retrieval behind an HTTP
  adapter implementing the same port).

## Trade-offs

We give up independent deployability and per-component scaling, which we do not need yet, in
exchange for fewer moving parts. The risk is boundary erosion; the import-linter contracts in CI are
the mitigation.
