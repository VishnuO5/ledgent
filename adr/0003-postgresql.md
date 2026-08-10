# ADR-0003: PostgreSQL for persistent state

**Status:** Accepted

## Context
Ledgent needs to persist agent actions, policy decisions, and audit
events with strong consistency guarantees — an audit record must never be
lost or partially written.

## Decision
Use PostgreSQL (hosted free on Supabase or Neon).

## Alternatives Considered
- **SQLite** — fine for the billing service's simple demo state, but not
  suited to a service that may need concurrent writes from async workers
  later (Phase 6 onward).
- **MongoDB** — the data here is relational (actions reference agents,
  policies, approvals); a document store adds complexity without a clear
  benefit.

## Trade-offs
Requires a network hop to a managed Postgres instance rather than an
embedded database, which adds minor latency — acceptable for this project's
scale.

## Consequences
Audit and policy tables can use foreign keys and transactions, which matters
once idempotency and approval flows are added (Phase 5–6).
