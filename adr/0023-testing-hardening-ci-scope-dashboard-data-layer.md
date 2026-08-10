# ADR-0023: Testing Hardening, CI Scope, and the Dashboard Data Layer

## Status
Accepted

## Context
ADR-0021/0022 shipped the Effect Ledger, Saga reconciliation, and Agent
Identity layers with a first round of tests. Three things were still
open: whether `reconcile()` was actually safe under concurrency (never
exercised), whether the existing CI configuration needed any change to
cover the new code, and how a future dashboard would actually read this
data. This ADR covers all three, plus a real correctness bug the testing
work here found.

## Decisions

### 1. Reconciliation concurrency (Phase 7)
`tests/test_reconciliation_concurrency.py` fires ten threads at
`reconcile()` for the same action id. Exactly one thread completes the
full reconciliation; the other nine hit the existing
`action.state != RECONCILIATION_NEEDED` guard under
`action_store.lock_for()` and raise `ReconciliationError` cleanly. No
code change was needed for this — `reconcile()` already used the same
per-action lock pattern ADR-0016 established for `execute_action()` — but
the guarantee had never actually been exercised under concurrency before
this test existed.

### 2. Tracing was built but never wired in
`app/ledger/tracing.py` (ADR-0021) shipped with 0% test coverage — the
`span()` context manager existed and worked in isolation, but nothing in
`app/agent/orchestrator.py` ever called it. That's a real gap between
"a Phase 6 feature exists" and "a Phase 6 feature does anything." Fixed
by wrapping `run_case`'s three stages (context gathering, reasoning,
proposal/policy/execution) and `execute_action`'s tool call in `span()`,
each keyed by the action id as correlation id. `tests/test_tracing.py`
proves a real `run_case()` run produces a real, orderable waterfall, not
just that the context manager itself works.

### 3. A real bug: effect-key attempt counting spanned all-time history
`LedgerStore._count_attempts` (as originally written) counted every row
that had EVER existed for an effect_key, with no regard for whether a
prior incident had already been resolved. Caught by
`tests/test_seed_script.py`'s determinism test running the seed
generator (see #4 below) at a scale where a subscription+amount effect
key was reused twice — because the same subscription can legitimately be
refunded the identical amount on two separate, unrelated occasions,
producing the same semantic effect_key both times, a long-since-SETTLED
first incident was silently inflating the second, unrelated incident's
attempt counter, in one observed case pushing it straight to
`reconcile()`'s escalation cap before it ever got a real retry.

Fixed by `_count_attempts_since_last_resolution`: walk backward from the
newest row for an effect_key and stop counting at the first row in a
terminal status (SETTLED/RECONCILED/ESCALATED/FAILED). A resolved
incident's history no longer leaks into a new one for the same key.
`tests/test_ledger.py::test_a_new_incident_after_resolution_does_not_inherit_old_attempt_count`
is the regression test.

This is exactly the kind of bug the project's own review of its earlier
plan warned about wanting to avoid ("untested edge cases... should not
be there") — found here specifically because a large-scale, multi-run
test existed to find it, not by inspection.

### 4. CI/CD (Phase 8): no workflow changes needed, one scope gap closed
`.github/workflows/ci.yml` already installs from `requirements.txt`
(unchanged — no new dependencies), runs `ruff check`, `ruff format
--check`, `mypy`, `bandit`, `pip-audit`, and the full `pytest` suite
with coverage, then builds both Docker images. `docker/Dockerfile`
already does `COPY app ./app`, so the new `app/ledger/` and
`app/identity/` packages are included with zero Dockerfile changes.
Verified by running every one of those exact commands locally against
the patched repo before packaging this batch, not by inspection alone.

The one real gap: `pyproject.toml`'s `[tool.mypy] files` and both the
Makefile's and CI's `bandit` invocations covered `app` and
`billing_service` but not the new top-level `scripts/` directory
(`scripts/seed_demo_data.py`, see #5). Both are updated to include
`scripts` — a genuine, small, necessary CI scope fix, not busywork.

No frontend deploy job exists yet because no frontend exists yet (see
#6) — adding one now would be dead CI configuration for a directory that
doesn't exist.

### 5. Deterministic synthetic dataset generator (Phase 9, build-order step 1)
`scripts/seed_demo_data.py` drives the REAL orchestrator
(`run_case`, `resolve_approval`, `execute_action`, `reconcile`) against
a small fake billing backend that stands in for
`app/integrations/billing_client.py` for the script's duration only.
Every produced AgentAction, audit event, ledger row, and evidence bundle
went through the actual policy gate, state machine, and reconciliation
logic — this is not hand-inserted fake database rows. Failure-injection
rates (85% normal / 6% ambiguous-resolved-by-recheck / 5%
ambiguous-retry-succeeds / 4% definite failure) are named constants,
not tuned-until-it-looks-good numbers, and the whole run is seeded via
`random.Random(seed)` for full determinism — proven by
`tests/test_seed_script.py`, including the attempt-counting bug fix in
#3 that determinism testing at scale actually caught.

### 6. Dashboard aggregate endpoints (Phase 9, partial — deliberately no frontend yet)
Five new read-only endpoints in `app/main.py` (`GET /api/dashboard/summary`,
`GET /api/actions`, `GET /api/actions/{id}/evidence`,
`GET /api/reconciliation/board`, `GET /api/agents`) serve the data a
future dashboard would read, backed by two small additions to existing
stores: `LedgerStore.list_all()` and `AuditStore.list_action_snapshots()`
(paginated, state-filterable). `tests/test_dashboard_api.py` exercises
all five against real data produced by actually running orchestrator
code, via `TestClient`, the same pattern `tests/test_api_approvals.py`
already established.

**No React/Vite/shadcn frontend is included in this batch.** Building a
five-page frontend to the same tested, reviewed standard as everything
above is a materially different kind of work (a new toolchain, a new
test strategy, a new deploy target) and doing it hastily in the same
pass as backend work would produce exactly the shallow, undefendable
result this project has been trying to avoid. This ADR ships the data
layer the frontend will sit on, fully tested; the frontend itself is
the next deliverable, matching the plan's own build order (seed data
and aggregate endpoints before any UI work).

## Consequences
- 123/123 tests pass (up from 107 after ADR-0021/0022's batch), plus
  ruff check, ruff format --check, mypy (52 files, `scripts` now
  included), and bandit (`app billing_service scripts`) all clean, and
  `pip-audit` reports no known vulnerabilities.
- Overall coverage 89.3%; every new module in this batch and ADR-0021/22's
  batch is at or near 100%, with the two lowest-coverage files
  (`billing_client.py`, `salesforce.py`) unchanged from before this
  batch and already documented as thin HTTP-wrapper modules whose
  exception branches are exercised via mocking in the tests that use
  them, not directly.
- The attempt-counting fix in #3 changes ledger behavior only for the
  (rare) case of a reused effect_key after a prior resolution; every
  other tested behavior from ADR-0021 is unchanged.
