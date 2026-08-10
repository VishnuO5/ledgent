"""
In-memory cache of agent actions, keyed by action id, sitting in front of
the Phase 6 audit DB (app/audit/store.py). Reads check memory first so a
same-process request stays fast; on a miss they fall back to the
persisted snapshot -- the case that actually matters once Phase 6's ARQ
worker runs `run_case` in a different process than the FastAPI process
serving `GET /v1/agent/cases/{id}` or the approval endpoints. Every
`save()` writes through to the DB immediately, so the snapshot is never
more than one transition behind, no matter which process wrote it.

This used to be a plain dict with a documented "a real system persists
these to Postgres" placeholder comment. Phase 6 is that real system --
this is intentionally still a small class, not deleted, because the
in-memory fast path is a genuine, worthwhile optimization on top of it,
not a leftover.
"""

from __future__ import annotations

import threading
from collections import defaultdict

from app.agent.models import AgentAction
from app.audit.store import audit_store


class ActionStore:
    def __init__(self) -> None:
        self._actions: dict[str, AgentAction] = {}
        # Phase 7 fix (see ADR-0016 and tests/test_concurrency.py): two
        # threads in the SAME process resolving/executing the same action
        # concurrently (e.g. a doubly-clicked approval button hitting one
        # uvicorn worker) used to race on `action.state` mutation itself,
        # independently of the Redis idempotency guard, which only ever
        # protected the tool call -- not the state-machine bookkeeping
        # around it. One `threading.Lock` per action_id serializes every
        # `_transition()` touching that action within this process. A
        # `_meta_lock` guards creation of each per-action lock so two
        # threads can't race on *that* either.
        self._locks: dict[str, threading.Lock] = defaultdict(threading.Lock)
        self._meta_lock = threading.Lock()

    def save(self, action: AgentAction) -> None:
        self._actions[action.id] = action
        audit_store.persist_action_snapshot(action)

    def get(self, action_id: str) -> AgentAction | None:
        cached = self._actions.get(action_id)
        if cached is not None:
            return cached
        loaded = audit_store.load_action_snapshot(action_id)
        if loaded is not None:
            self._actions[action_id] = loaded
        return loaded

    def lock_for(self, action_id: str) -> threading.Lock:
        """Returns the single lock guarding all state transitions for one
        action id, creating it on first use. Cross-process concurrency
        (two separate uvicorn/worker processes) is still guarded solely by
        the atomic Redis idempotency claim in execute_action — this lock
        only closes the in-process race, which is the one a plain Redis
        SET NX EX cannot: two threads can both be mid-way through Python
        bytecode mutating the same `AgentAction` object before either of
        them has even reached the Redis call."""
        with self._meta_lock:
            return self._locks[action_id]

    def clear(self) -> None:
        """Test-only: clears the in-memory cache so a test starts cold."""
        self._actions.clear()
        with self._meta_lock:
            self._locks.clear()


action_store = ActionStore()
