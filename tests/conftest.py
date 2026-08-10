"""
Test-wide fixtures. Every external dependency this project talks to gets
the same treatment here: swap in an in-memory/fake implementation behind
the exact same interface production code uses, so the suite never needs
a live Redis, Postgres, or ARQ worker process running. This mirrors how
Salesforce and billing_service calls are already mocked/run locally
elsewhere in the project — no live external dependency in the test
suite, ever.
"""

from __future__ import annotations

import uuid

import fakeredis
import pytest
from arq.connections import ArqRedis

from app.agent.store import action_store
from app.audit.db import configure_engine
from app.queue.pool import set_pool_override
from app.security.idempotency import idempotency_store


@pytest.fixture(autouse=True)
def _fake_redis():
    fake_client = fakeredis.FakeRedis(decode_responses=True)
    idempotency_store._client = fake_client
    yield
    fake_client.flushall()
    idempotency_store._client = None


@pytest.fixture(autouse=True)
def _fresh_audit_db():
    """A brand-new in-memory SQLite DB per test, so audit events and
    action snapshots from one test never leak into another. Uses a
    unique URL per test (rather than one shared ':memory:' constant) so
    even tests that create the engine more than once never collide."""
    configure_engine(f"sqlite:///file:{uuid.uuid4().hex}?mode=memory&cache=shared&uri=true")
    action_store.clear()
    yield


@pytest.fixture
def fake_arq_pool():
    """An ArqRedis pool backed by fakeredis instead of a live Redis, for
    tests that enqueue jobs through app.queue.pool.get_arq_pool(). Not
    autouse: most tests never touch the queue at all, and unconditionally
    wiring a fake pool would mask a missing get_arq_pool() call."""
    fake_client = fakeredis.aioredis.FakeRedis(decode_responses=False)
    pool = ArqRedis(connection_pool=fake_client.connection_pool)
    set_pool_override(pool)
    yield pool
    set_pool_override(None)
