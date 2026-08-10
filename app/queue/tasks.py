"""
ARQ task functions. Registered with the worker in
app/queue/worker_settings.py and enqueued from
app/main.py::create_agent_case.

`run_case` (app/agent/orchestrator.py) is synchronous -- it makes
blocking httpx calls to the billing service and, in a real deployment,
to Salesforce. Running it directly inside this `async def` would block
the worker's single event loop for the duration of every case, which
defeats the point of a task queue (ADR-0012 talks through the
trade-off). `asyncio.to_thread` runs it on a worker thread instead, so
the ARQ event loop stays free to pick up other jobs concurrently -- the
same reason FastAPI itself runs sync path-operation functions in a
thread pool.
"""

from __future__ import annotations

import asyncio
import logging

logger = logging.getLogger(__name__)


async def run_case_task(
    ctx: dict,
    *,
    action_id: str,
    case_id: str,
    subscription_id: str,
    caller_role_value: str,
) -> dict:
    # Imported inside the task, not at module top-level: this module is
    # imported by both the FastAPI process (to enqueue) and the worker
    # process (to register), and importing app.agent.orchestrator eagerly
    # would also eagerly import+register every MCP tool twice in tests
    # that construct multiple worker instances. Deferring the import
    # keeps that side effect scoped to when a job actually runs.
    from app.agent.orchestrator import run_case
    from app.observability.metrics import QUEUE_JOBS_COMPLETED
    from app.policy.types import Role

    logger.info(
        "Worker picked up case",
        extra={"action_id": action_id, "case_id": case_id, "correlation_id": action_id},
    )
    try:
        action = await asyncio.to_thread(
            run_case,
            case_id=case_id,
            subscription_id=subscription_id,
            caller_role=Role(caller_role_value),
            action_id=action_id,
        )
        QUEUE_JOBS_COMPLETED.labels(outcome="ok").inc()
        return {"action_id": action.id, "state": action.state.value}
    except Exception:
        QUEUE_JOBS_COMPLETED.labels(outcome="error").inc()
        logger.exception(
            "Worker job failed", extra={"action_id": action_id, "correlation_id": action_id}
        )
        raise
