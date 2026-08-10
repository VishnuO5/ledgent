"""
Atomic idempotency via Redis SET NX EX, matching ADR-0004 and ADR-0009.
Used to guarantee an action's tool call can never execute twice — even if
two approval webhook deliveries (or a network retry) race each other —
without relying only on in-process state checks, which aren't safe against
true concurrent requests handled on separate threads.
"""

from __future__ import annotations

import logging
from functools import lru_cache

import redis

from app.config import settings

logger = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def get_redis_client() -> redis.Redis:
    return redis.Redis.from_url(settings.redis_url, decode_responses=True)


class IdempotencyStore:
    def __init__(self, client: redis.Redis | None = None) -> None:
        self._client = client

    @property
    def client(self) -> redis.Redis:
        return self._client or get_redis_client()

    def acquire(self, key: str, ttl_seconds: int = 3600) -> bool:
        """
        Atomically claims `key` if and only if it doesn't already exist.
        Returns True if this call is the one that gets to proceed, False
        if the key was already claimed — i.e. this is a duplicate.

        This is a single atomic Redis command (SET ... NX EX), not a
        separate GET-then-SET — that distinction is the entire point:
        a check-then-write done as two operations has a race window a
        single atomic command does not.
        """
        return bool(self.client.set(name=key, value="claimed", nx=True, ex=ttl_seconds))


idempotency_store = IdempotencyStore()
