# ADR-0004: Redis for idempotency keys and task queueing

**Status:** Accepted

## Context
Two later requirements need a fast, atomic key-value store: (1) idempotency
checks that must use an atomic "set if not exists" to avoid race conditions
between concurrent retries, and (2) a task queue (ARQ) backend for async
agent execution.

## Decision
Use Redis (hosted free on Upstash) for both.

## Alternatives Considered
- **Postgres advisory locks** — could handle idempotency alone, but doesn't
  give us a queue backend, so we'd need a second piece of infrastructure
  anyway.

## Trade-offs
Adds a second stateful dependency beyond Postgres. Justified because it
serves two real needs (idempotency + queueing) rather than one.

## Consequences
`SET key value NX EX ttl` becomes the core idempotency primitive used in
Phase 5.
