"""
Phase 7: real concurrency tests, not just sequential double-calls.

Every prior "duplicate execution" test in this project (Phase 5's
test_idempotency_check_blocks_second_execution_even_if_state_guard_bypassed,
Phase 6/7's adversarial suite) calls execute_action() or the approval
endpoint TWICE, in sequence, on the same thread. That proves the
idempotency key logic is correct, but it does not prove anything about
what happens when two requests genuinely race — e.g. a person double-
clicking an "Approve" button, or a retried webhook arriving while the
first delivery is still mid-flight.

Writing this file surfaced a real bug: with N threads calling
execute_action() concurrently on the SAME AgentAction object, the
Redis-backed idempotency claim correctly ensured only one thread ever
called the real tool -- but the LOSING threads still raced each other
(and the winner) to mutate `action.state` via `_transition()`, and
several of them hit `InvalidTransitionError` (e.g. attempting
FAILED -> FAILED or FAILED -> EXECUTING) because Python's GIL does not
serialize a multi-statement read-then-write like `_transition` does.
That's a real, reproducible bug independent of and orthogonal to the
Redis idempotency guarantee itself.

The fix (app/agent/store.py's `lock_for()`, used by
app/agent/orchestrator.py's execute_action() and resolve_approval()) is
documented in ADR-0016. These tests assert the FIXED behavior — see the
ADR and this file's git history / PR description for how to reproduce
the pre-fix crash by temporarily removing the `with action_store.lock_for(...)`
block.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.agent.models import AgentAction
from app.agent.orchestrator import execute_action, resolve_approval
from app.agent.state import AgentState
from app.agent.store import action_store
from app.config import settings
from app.main import app
from app.mcp import tools as _register_tools  # noqa: F401
from app.policy.types import Role

client = TestClient(app)

CONCURRENCY = 25


def _sign(body: bytes) -> str:
    return hmac.new(settings.hmac_secret.encode(), body, hashlib.sha256).hexdigest()


def test_concurrent_execute_action_calls_result_in_exactly_one_tool_call() -> None:
    """N threads all call execute_action() on the same APPROVED action at
    once. Only one may ever reach the real tool call; the rest must be
    cleanly blocked (or, if they arrive after the winner has already
    finished, cleanly short-circuited) — never an unhandled exception."""
    action = AgentAction(case_id="race-case")
    action.state = AgentState.APPROVED
    action.proposed_tool = "billing.get_subscription"
    action.proposed_args = {"subscription_id": "sub_1001"}
    action_store.save(action)

    call_count = {"n": 0}
    call_lock = threading.Lock()

    def fake_call(*_args: object, **_kwargs: object) -> dict:
        with call_lock:
            call_count["n"] += 1
        return {
            "id": "sub_1001",
            "customer_id": "cust_001",
            "status": "ACTIVE",
            "amount_cents": 4999,
            "updated_at": "2026-01-01T00:00:00Z",
        }

    errors: list[BaseException] = []

    def worker() -> None:
        try:
            execute_action(action)
        except BaseException as exc:
            errors.append(exc)

    with patch("app.mcp.registry.registry.call", side_effect=fake_call):
        with ThreadPoolExecutor(max_workers=CONCURRENCY) as pool:
            list(pool.map(lambda _: worker(), range(CONCURRENCY)))

    assert errors == [], f"execute_action raised under concurrency: {errors}"
    assert call_count["n"] == 1, (
        f"the real tool must be called exactly once, not {call_count['n']} times"
    )
    assert action.state == AgentState.SUCCEEDED


def test_concurrent_execute_action_calls_produce_correct_final_audit_state() -> None:
    """Beyond "no crash": the action must end up in a real terminal state
    with a coherent audit trail, not silently corrupted by the race."""
    action = AgentAction(case_id="race-case-2")
    action.state = AgentState.APPROVED
    action.proposed_tool = "billing.issue_refund"
    action.proposed_args = {
        "subscription_id": "sub_1002",
        "amount_cents": 1500,
        "reason": "test",
    }
    action_store.save(action)

    def fake_call(*_args: object, **_kwargs: object) -> dict:
        return {
            "refund_id": "ref_race",
            "subscription_id": "sub_1002",
            "amount_cents": 1500,
            "status": "ISSUED",
            "created_at": "2026-01-01T00:00:00Z",
        }

    with patch("app.mcp.registry.registry.call", side_effect=fake_call):
        with ThreadPoolExecutor(max_workers=CONCURRENCY) as pool:
            list(pool.map(lambda _: execute_action(action), range(CONCURRENCY)))

    assert action.state == AgentState.SUCCEEDED
    assert action.result is not None
    assert action.result["refund_id"] == "ref_race"
    # Exactly one EXECUTING->SUCCEEDED pair should appear in the audit
    # trail; every other thread must have been short-circuited before
    # writing any transition at all (the terminal-state check at the top
    # of execute_action), not merely blocked at the Redis layer.
    executing_events = [e for e in action.audit_trail if e.to_state == AgentState.EXECUTING]
    assert len(executing_events) == 1


def test_concurrent_signed_approval_requests_only_one_executes() -> None:
    """Simulates a doubly-clicked (or maliciously replayed-in-parallel)
    approval button: N concurrent, all VALIDLY signed, HTTP requests
    hitting POST /v1/approvals/{id}/approve for the same pending action.
    Exactly one must succeed (200) and actually execute; every other
    concurrent request must be rejected (403, not awaiting approval) —
    never a 500 or an unhandled exception reaching the client."""
    action = AgentAction(case_id="race-case-3")
    action.state = AgentState.APPROVAL_REQUIRED
    action.proposed_tool = "billing.issue_refund"
    action.proposed_args = {
        "subscription_id": "sub_1003",
        "amount_cents": 2500,
        "reason": "test",
    }
    action_store.save(action)

    body = json.dumps({"resolver_role": Role.ADMIN.value}).encode()
    signature = _sign(body)

    def fake_call(*_args: object, **_kwargs: object) -> dict:
        return {
            "refund_id": "ref_concurrent_approve",
            "subscription_id": "sub_1003",
            "amount_cents": 2500,
            "status": "ISSUED",
            "created_at": "2026-01-01T00:00:00Z",
        }

    statuses: list[int] = []
    statuses_lock = threading.Lock()

    def worker() -> None:
        resp = client.post(
            f"/v1/approvals/{action.id}/approve",
            content=body,
            headers={"x-signature": signature, "content-type": "application/json"},
        )
        with statuses_lock:
            statuses.append(resp.status_code)

    with patch("app.mcp.registry.registry.call", side_effect=fake_call):
        with ThreadPoolExecutor(max_workers=CONCURRENCY) as pool:
            list(pool.map(lambda _: worker(), range(CONCURRENCY)))

    assert statuses.count(200) == 1, f"expected exactly one 200, got statuses={statuses}"
    assert all(s in (200, 403) for s in statuses), f"unexpected status code in {statuses}"
    final = action_store.get(action.id)
    assert final is not None
    assert final.state == AgentState.SUCCEEDED


def test_concurrent_resolve_approval_calls_only_one_wins() -> None:
    """Same guarantee as above, but calling resolve_approval() directly
    (bypassing HTTP/HMAC) to isolate the orchestrator-level locking fix
    from the API layer."""
    action = AgentAction(case_id="race-case-4")
    action.state = AgentState.APPROVAL_REQUIRED
    action.proposed_tool = "billing.get_subscription"
    action.proposed_args = {"subscription_id": "sub_1004"}
    action_store.save(action)

    def fake_call(*_args: object, **_kwargs: object) -> dict:
        return {
            "id": "sub_1004",
            "customer_id": "cust_004",
            "status": "CANCELLED",
            "amount_cents": 999,
            "updated_at": "2026-01-01T00:00:00Z",
        }

    outcomes: list[str] = []
    outcomes_lock = threading.Lock()

    def worker() -> None:
        try:
            resolve_approval(action.id, approve=True, resolver_role=Role.ADMIN)
            with outcomes_lock:
                outcomes.append("ok")
        except Exception as exc:  # ApprovalError expected for losers
            with outcomes_lock:
                outcomes.append(type(exc).__name__)

    with patch("app.mcp.registry.registry.call", side_effect=fake_call):
        with ThreadPoolExecutor(max_workers=CONCURRENCY) as pool:
            list(pool.map(lambda _: worker(), range(CONCURRENCY)))

    assert outcomes.count("ok") == 1
    assert all(o in ("ok", "ApprovalError") for o in outcomes)
