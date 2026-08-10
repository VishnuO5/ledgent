"""
Accessor for the shared ARQ/Redis connection pool used to enqueue jobs
from the FastAPI process. Mirrors the override pattern already used in
app/security/idempotency.py: production gets a real Redis-backed
ArqRedis from `create_pool`; the test suite swaps in one built on
fakeredis (see tests/conftest.py) so no live Redis is required, exactly
like every other Redis touchpoint in this project.
"""

from __future__ import annotations

import logging

from arq.connections import ArqRedis, RedisSettings, create_pool

from app.config import settings

logger = logging.getLogger(__name__)

_pool_override: ArqRedis | None = None


def set_pool_override(pool: ArqRedis | None) -> None:
    """Test-only seam. Production code never calls this."""
    global _pool_override
    _pool_override = pool


async def get_arq_pool() -> ArqRedis:
    if _pool_override is not None:
        return _pool_override
    return await create_pool(RedisSettings.from_dsn(settings.redis_url))
