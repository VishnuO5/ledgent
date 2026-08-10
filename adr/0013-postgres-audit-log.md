# ADR-0013: Postgres-backed Audit Log (SQLite Fallback for Dev/Test)

## Status
Accepted (Phase 6)

## Context
Through Phase 5, an action's history lived only in
`AgentAction.audit_trail`, an in-memory Pydantic list that vanished the
moment the process restarted, and was only ever visible by fetching the
whole action object. The project's design goals (Section 2 of the
project plan) require every action to be "fully auditable and
reconstructable after the fact" — that's not true of data that dies with
the process. Phase 6 also introduces a second, independent reason this
needed to change: once case execution moves to a separate ARQ worker
process (ADR-0012), an in-memory store can no longer be the source of
truth for an action's current state, because the API process serving
`GET /v1/agent/cases/{id}` may not be the process that ran the case.

## Decision
Two tables, both defined in `app/audit/models.py` via SQLAlchemy:

- **`audit_events`** — append-only. One row per state transition, ever,
  written from the single `_transition()` choke-point in
  `app/agent/orchestrator.py` that every state change already passes
  through. Each row carries a `correlation_id` (the action's id),
  `event_type` (`STATE_TRANSITION` / `POLICY_DECISION` /
  `APPROVAL_DECISION` / `EXECUTION_RESULT`, inferred from which states
  are involved), the actor's role if any, a human-readable `detail`
  string, and a JSON payload for anything structured worth keeping.
  `GET /v1/audit/{action_id}` replays this in order.
- **`action_snapshots`** — a single upserted row per action holding its
  full current JSON state. This is what `app/agent/store.py`'s
  `ActionStore` falls back to on a cache miss, making it the real
  cross-process source of truth for "what is this action's state right
  now" — see ADR-0012.

**Production target is Postgres** — `docker/docker-compose.yml` already
runs one (from Phase 0), and `DATABASE_URL` points `app/audit/db.py` at
it. **This sandbox and the test suite have no live Postgres binary
available**, so the default (and every test) falls back to SQLite —
exactly the same "documented, honest, pluggable backend" pattern already
used for Redis (`fakeredis` in tests, ADR-0004/0009) and for hosting
(Render's no-card free tier, see README). SQLAlchemy's Core/ORM layer is
identical either way; `configure_engine()` is the one function that
knows the difference, and nothing else in the codebase does.

## Consequences
- **Not a bolt-on side effect.** Every `_transition()` call writes both
  the audit row and (via each caller's existing `action_store.save()`
  calls) the snapshot — Phase 6 didn't have to touch every call site
  individually to get this, because Phase 4's choice to funnel every
  state change through one function paid off again here.
- **Tests never share state.** `tests/conftest.py`'s
  `_fresh_audit_db` fixture calls `configure_engine()` with a brand-new,
  uniquely-named in-memory SQLite URL before every single test, so audit
  rows from one test can never leak into another — verified directly in
  `tests/test_audit.py` and indirectly by the whole suite passing
  independent of run order.
- **Honest scope limit:** there is no migration tool (Alembic) wired up.
  `Base.metadata.create_all()` is sufficient for a project at this
  stage, and adding a migrations framework for two tables that haven't
  changed shape yet would be exactly the kind of "real idea, not
  currently justified" this project's README already calls out
  elsewhere for other omissions. Worth naming as "what I'd add next" in
  an interview, not worth building for a two-table schema today.
