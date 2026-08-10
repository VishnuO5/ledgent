"""
Tests the real ARQ enqueue -> worker -> execute path end to end, backed
by fakeredis instead of a live Redis (this sandbox has no Redis binary,
same documented trade-off as Phase 5 -- see ADR-0012). This is not a
mock of ARQ: a real arq.worker.Worker instance picks the job up off a
real (fake-backed) queue and runs the real `run_case_task` coroutine,
which calls the real orchestrator.

Two real, sandbox-specific limitations were found while writing this and
are patched here rather than hidden, the same "found a real gap, fixed
it, documented it" pattern Phase 5 used for the phone-regex/timestamp
bug (ADR-0011):

1. arq's startup banner calls Redis `INFO`, which fakeredis's async
   server doesn't implement -- `_noop_log_redis_info` replaces that one
   logging call with a no-op.
2. fakeredis's async server binds its internal asyncio.Queue to whichever
   event loop first touches it. Calling `asyncio.run()` more than once
   (each call spins up a brand-new loop) breaks that binding with
   `RuntimeError: bound to a different event loop`. The fix is to do the
   enqueue AND the worker run inside one `asyncio.run()` call per test --
   which is also what a real deployment's single long-running worker
   process does. This isn't papering over a bug so much as the tests
   previously modeling something arq + fakeredis together genuinely
   don't support (two independent short-lived event loops sharing one
   fake connection).
"""

from __future__ import annotations

import asyncio
from unittest.mock import patch

import arq.worker as arq_worker_module
import fakeredis
import pytest
from arq.connections import ArqRedis
from arq.worker import Worker

from app.agent.state import AgentState
from app.agent.store import action_store
from app.audit.store import audit_store
from app.mcp.registry import registry
from app.queue.tasks import run_case_task


async def _noop_log_redis_info(redis, log_func) -> None:
    log_func("fakeredis (sandbox mode) -- INFO not supported, skipping banner")


@pytest.fixture
def fake_arq_redis():
    fake_client = fakeredis.aioredis.FakeRedis(decode_responses=False)
    return ArqRedis(connection_pool=fake_client.connection_pool)


async def _enqueue_run_and_fetch_result(pool: ArqRedis, **job_kwargs) -> dict:
    """Enqueues one job, runs a real ARQ worker in burst mode against the
    same pool within the same event loop, and returns the job's result.
    All in one coroutine -- see module docstring, point 2."""
    job = await pool.enqueue_job("run_case_task", **job_kwargs)
    assert job is not None

    with patch.object(arq_worker_module, "log_redis_info", _noop_log_redis_info):
        worker = Worker(functions=[run_case_task], redis_pool=pool, burst=True, poll_delay=0)
        await worker.async_run()
        result = await job.result(timeout=5)
        await worker.close()
    return result


def test_enqueue_and_worker_execution_completes_case(fake_arq_redis, monkeypatch) -> None:
    """A case that resolves to APPROVAL_REQUIRED (refunds are HIGH risk,
    for every role -- see ADR-0008) runs to completion through the real
    queue + real worker, ending in the same state the synchronous path
    would reach."""
    action_id = "queue-test-action-1"

    def fake_call(name: str, **kwargs):
        if name == "billing.get_subscription":
            return {
                "id": kwargs["subscription_id"],
                "status": "CANCELLED",
                "amount_cents": 2500,
            }
        raise AssertionError(f"unexpected tool call in this test: {name}")

    monkeypatch.setattr(registry, "call", fake_call)

    result = asyncio.run(
        _enqueue_run_and_fetch_result(
            fake_arq_redis,
            action_id=action_id,
            case_id="case-queue-1",
            subscription_id="sub_queue_1",
            caller_role_value="agent",
        )
    )

    assert result["action_id"] == action_id
    assert result["state"] == AgentState.APPROVAL_REQUIRED.value

    # And the snapshot the API would actually poll reflects the same thing
    # -- read through a *fresh* in-memory cache, proving this came from
    # the DB-backed snapshot and not a same-process dict that happened to
    # still have it (see app/agent/store.py).
    action_store.clear()
    persisted = action_store.get(action_id)
    assert persisted is not None
    assert persisted.state == AgentState.APPROVAL_REQUIRED


def test_worker_job_records_full_audit_timeline(fake_arq_redis, monkeypatch) -> None:
    """The audit trail written by a worker-executed case is exactly as
    complete as one written by the synchronous path -- proving Phase 6's
    async dispatch didn't quietly drop the audit requirement."""
    action_id = "queue-test-action-2"

    def fake_call(name: str, **kwargs):
        if name == "billing.get_subscription":
            return {"id": kwargs["subscription_id"], "status": "ACTIVE", "amount_cents": 1000}
        raise AssertionError(f"unexpected tool call in this test: {name}")

    monkeypatch.setattr(registry, "call", fake_call)

    asyncio.run(
        _enqueue_run_and_fetch_result(
            fake_arq_redis,
            action_id=action_id,
            case_id="case-queue-2",
            subscription_id="sub_queue_2",
            caller_role_value="agent",
        )
    )

    timeline = audit_store.get_timeline(action_id)
    to_states = [event["to_state"] for event in timeline]
    assert to_states == ["CONTEXT_GATHERING", "REASONING", "FAILED"]


def test_worker_picked_up_case_survives_a_process_boundary_style_read(
    fake_arq_redis, monkeypatch
) -> None:
    """Simulates the real-deployment shape Phase 6 targets: the worker
    "process" (this coroutine) persists an action the API "process"
    (a brand-new ActionStore instance, standing in for a separate
    Python process with its own empty in-memory dict) can still read
    correctly, purely through the shared DB snapshot."""
    from app.agent.store import ActionStore

    action_id = "queue-test-action-4"

    def fake_call(name: str, **kwargs):
        if name == "billing.get_subscription":
            return {"id": kwargs["subscription_id"], "status": "CANCELLED", "amount_cents": 750}
        raise AssertionError(f"unexpected tool call in this test: {name}")

    monkeypatch.setattr(registry, "call", fake_call)

    asyncio.run(
        _enqueue_run_and_fetch_result(
            fake_arq_redis,
            action_id=action_id,
            case_id="case-queue-4",
            subscription_id="sub_queue_4",
            caller_role_value="agent",
        )
    )

    other_process_store = ActionStore()
    action = other_process_store.get(action_id)
    assert action is not None
    assert action.state == AgentState.APPROVAL_REQUIRED
