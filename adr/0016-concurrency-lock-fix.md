# ADR-0016: Per-Action Locking to Fix a Real State-Machine Race Condition

## Status
Accepted

## Context
While writing `tests/test_concurrency.py` for Phase 7, firing 8-25
concurrent threads at `execute_action()` for the same `AgentAction`
object reproduced a real, reproducible bug:

```
InvalidTransitionError('Cannot transition from AgentState.FAILED to AgentState.FAILED')
InvalidTransitionError('Cannot transition from AgentState.FAILED to AgentState.EXECUTING')
```

The Redis `SET NX EX` idempotency claim (ADR-0009) worked exactly as
designed — only one thread ever won the claim and only one real tool
call ever happened. But the LOSING threads still each called
`_transition(action, AgentState.FAILED, ...)`, which reads
`action.state`, validates it, and writes a new value, as three separate
Python statements. CPython's GIL does not make that sequence atomic:
thread B could read `action.state` (still `APPROVED`, correctly), get
switched out mid-function, and by the time it resumed and tried to
write `FAILED`, thread A (the winner) had already advanced
`action.state` to `EXECUTING` or `SUCCEEDED` — so B's `_transition`
raised, because the pre-read `current` value it validated against was
already stale.

This is a genuinely different failure mode than the one ADR-0009
addresses: ADR-0009 stops a *duplicate business-side-effect* (a second
real refund); this bug was a *bookkeeping* race in the state machine
sitting on top of that already-correct guarantee, and it surfaced as an
unhandled exception propagating out of `execute_action` (and, via
`resolve_approval`, potentially out of the `POST /v1/approvals/{id}/approve`
endpoint as an unhandled 500) rather than a clean, expected outcome.

## Decision
Add one `threading.Lock` per action id, created lazily in
`ActionStore.lock_for()` (`app/agent/store.py`) and guarded by its own
`_meta_lock` so two threads can't race on creating the per-action lock
itself. `execute_action()` and `resolve_approval()`
(`app/agent/orchestrator.py`) both acquire this lock around their
entire state-reading-and-mutating body — not just around the Redis
call.

Two additional decisions worth naming:

1. **Idempotent short-circuit for terminal states.** At the top of the
   locked section, `execute_action` now checks
   `if action.state in (SUCCEEDED, FAILED): return action` before doing
   anything else. This means a thread that acquires the lock AFTER
   another thread already finished doesn't even attempt a doomed
   transition — it just returns the real, final result. This is the
   correct idempotent behavior for a retry, not an error case.
2. **Lock scope in `resolve_approval`.** The lock is released before
   calling `execute_action` (which acquires the same lock itself) —
   `threading.Lock` is not reentrant, so holding it across that call
   would deadlock a thread against itself.

## What This Does Not Fix
This lock only closes the **in-process** race (multiple threads inside
one Python process — e.g. one uvicorn worker handling a doubly-clicked
approval button). It does nothing for a genuinely **cross-process**
race (two separate uvicorn worker processes, or the API process and the
ARQ worker process, both somehow reaching `execute_action` for the same
action at once) — that guarantee still comes entirely from the Redis
`SET NX EX` claim, which is why ADR-0009's design is still necessary
and correct on its own. The two mechanisms protect different things and
neither is redundant with the other:

| | protects against | scope |
|---|---|---|
| Redis idempotency claim (ADR-0009) | a second real refund | cross-process |
| `action_store.lock_for()` (this ADR) | an unhandled exception from racing state mutation | in-process |

## Consequences
- `tests/test_concurrency.py` proves 25 concurrent threads produce
  zero exceptions, exactly one real tool call, and a coherent audit
  trail (exactly one `EXECUTING` transition recorded).
- No behavior change for the single-caller path — the lock is
  uncontended in the overwhelmingly common case and costs one
  uncontended `threading.Lock.acquire()`/`release()` pair.
- `ActionStore.clear()` (test-only) now also clears `_locks`, so tests
  don't accumulate one lock object per action id across the whole test
  run.
