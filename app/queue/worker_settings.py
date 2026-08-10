"""
ARQ worker entrypoint. Run for real with:

    arq app.queue.worker_settings.WorkerSettings

This is a genuinely separate OS process from `uvicorn app.main:app` --
that separation is the entire point of Phase 6 (ADR-0012). It shares
nothing with the API process except Redis (the job queue) and the
audit database (the source of truth for action state), which is exactly
why Phase 6 also had to make `app/agent/store.py` DB-backed instead of
a bare in-memory dict: two processes can't share a Python dict.
"""

from __future__ import annotations

from arq.connections import RedisSettings

from app.audit.db import configure_engine
from app.config import settings
from app.observability.logging_config import configure_logging
from app.queue.tasks import run_case_task


async def startup(ctx: dict) -> None:
    configure_logging()
    configure_engine()


class WorkerSettings:
    # arq reads these as plain class attributes (not a dataclass) — this is
    # arq's own required shape for a worker settings class, not a mutable
    # default footgun, so the mutability lint is a false positive here.
    functions = [run_case_task]  # noqa: RUF012
    redis_settings = RedisSettings.from_dsn(settings.redis_url)
    on_startup = startup
    max_jobs = 10
    job_timeout = 120
