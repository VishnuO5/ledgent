"""
Full Phase 6 end-to-end: hits the real FastAPI async endpoint (not the
/sync one), which enqueues a real ARQ job onto a fakeredis-backed pool,
then runs a real ARQ worker in burst mode to process it, then polls the
real GET endpoint -- proving the whole chain the README/ADR-0012
describes actually works, not just each piece in isolation.

Uses httpx.AsyncClient(transport=ASGITransport(...)) rather than
FastAPI's TestClient here specifically because TestClient dispatches
each request through its own internal event-loop machinery, and
fakeredis's async server binds its internal queues to whichever loop
first touches them (see tests/test_queue.py's docstring for the same
issue found there). Driving the whole scenario -- enqueue, worker drain,
poll -- from one `asyncio.run()` block with one AsyncClient keeps
everything on a single loop, which is what a real deployment's actual
process boundaries look like anyway (one loop per process).
"""

from __future__ import annotations

import asyncio
from unittest.mock import patch

import arq.worker as arq_worker_module
import fakeredis
from arq.connections import ArqRedis
from arq.worker import Worker
from httpx import ASGITransport, AsyncClient

from app.main import app
from app.mcp.registry import registry
from app.queue.pool import set_pool_override
from app.queue.tasks import run_case_task


async def _noop_log_redis_info(redis, log_func) -> None:
    log_func("fakeredis (sandbox mode) -- INFO not supported, skipping banner")


async def _scenario() -> None:
    fake_client = fakeredis.aioredis.FakeRedis(decode_responses=False)
    pool = ArqRedis(connection_pool=fake_client.connection_pool)
    set_pool_override(pool)

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        with patch.object(registry, "call") as mock_call:
            mock_call.return_value = {
                "id": "sub_e2e_1",
                "status": "CANCELLED",
                "amount_cents": 3200,
            }
            create_response = await client.post(
                "/v1/agent/cases",
                json={
                    "case_id": "e2e-async-1",
                    "subscription_id": "sub_e2e_1",
                    "caller_role": "agent",
                },
            )
            assert create_response.status_code == 202
            body = create_response.json()
            assert body["status"] == "queued"
            action_id = body["action_id"]

            # Immediately after enqueueing (before the worker has run),
            # the placeholder is already pollable.
            immediate = await client.get(f"/v1/agent/cases/{action_id}")
            assert immediate.status_code == 200
            assert immediate.json()["state"] == "CREATED"

            with patch.object(arq_worker_module, "log_redis_info", _noop_log_redis_info):
                worker = Worker(
                    functions=[run_case_task], redis_pool=pool, burst=True, poll_delay=0
                )
                await worker.async_run()
                await worker.close()

        final = await client.get(f"/v1/agent/cases/{action_id}")
        assert final.status_code == 200
        assert final.json()["state"] == "APPROVAL_REQUIRED"

        timeline = await client.get(f"/v1/audit/{action_id}")
        assert timeline.status_code == 200
        assert len(timeline.json()["events"]) >= 4


def test_full_async_flow_enqueue_then_poll() -> None:
    try:
        asyncio.run(_scenario())
    finally:
        set_pool_override(None)
