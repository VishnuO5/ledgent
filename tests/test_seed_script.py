"""
Tests for scripts/seed_demo_data.py: proves the generator is genuinely
deterministic (same seed -> identical outcome distribution) and that it
actually drives real actions to real terminal states rather than
silently swallowing errors.
"""

from __future__ import annotations

import uuid

from app.agent.store import action_store
from app.audit.db import configure_engine
from app.security.idempotency import idempotency_store
from scripts.seed_demo_data import seed


def _reset_environment() -> None:
    """Simulates a fresh deploy: new DB, flushed Redis, cold in-process
    action cache. A real second run of the seed script happens against
    an environment like this, not one still holding the first run's
    ledger/audit history for the same synthetic subscription ids -- see
    the note on scripts/seed_demo_data.py's determinism assumption."""
    configure_engine(f"sqlite:///file:{uuid.uuid4().hex}?mode=memory&cache=shared&uri=true")
    idempotency_store.client.flushall()
    action_store.clear()


def test_seed_is_deterministic_for_a_given_seed() -> None:
    outcomes_a = seed(count=120, random_seed=7)
    _reset_environment()
    outcomes_b = seed(count=120, random_seed=7)
    assert outcomes_a == outcomes_b


def test_seed_produces_only_real_terminal_states() -> None:
    outcomes = seed(count=150, random_seed=11)
    assert sum(outcomes.values()) == 150
    # Every APPROVAL_REQUIRED and RECONCILIATION_NEEDED action is always
    # resolved before the script counts it -- only true terminal states
    # should remain.
    assert set(outcomes.keys()) <= {"SUCCEEDED", "FAILED", "REJECTED"}
    assert outcomes.get("SUCCEEDED", 0) > 0
    assert outcomes.get("FAILED", 0) > 0


def test_different_seeds_produce_different_distributions() -> None:
    outcomes_a = seed(count=100, random_seed=1)
    outcomes_b = seed(count=100, random_seed=2)
    assert outcomes_a != outcomes_b
