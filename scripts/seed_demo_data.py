"""
Phase 9 — deterministic synthetic dataset generator.

This does NOT hand-insert fake database rows. It drives the real
orchestrator (`run_case`, `resolve_approval`, `execute_action`) and the
real Saga compensator (`reconcile`) against a small, self-contained fake
billing backend that stands in for `app/integrations/billing_client.py`
for the duration of this script only. Every AgentAction, audit event,
ledger row, and evidence bundle this produces went through the actual
RBAC policy gate, the actual state machine, and the actual reconciliation
logic -- it's synthetic in the sense that the underlying "customers" and
"subscriptions" are made up, not in the sense that the system's behavior
is faked.

Deterministic and documented, per the project plan's own requirement:
every category below is assigned by a seeded `random.Random`, so the
same `--seed` always reproduces the same dataset, and the failure-
injection rates are named constants, not tuned-until-it-looks-good
magic numbers.

Usage:
    python scripts/seed_demo_data.py --count 300 --seed 42

Run this against a fresh database and a fresh Redis (a new deploy, or
`redis-cli FLUSHALL` in local dev). The idempotency layer (ADR-0009) is
effect-key-based, so re-running the script with the SAME seed against
Redis state left over from a previous run will correctly treat the
repeated refund attempts as duplicates of the same real-world effect and
block them -- that's the idempotency guarantee doing its job, not a bug
in this script.

Categories, assigned per proposed refund (rates are constants below,
not narrative dressing):

- NORMAL (85%): issue_refund succeeds on the first call.
- AMBIGUOUS_RESOLVED (6%): the first issue_refund call times out from
  the CALLER's point of view, but the fake backend actually committed
  the refund server-side -- reconciliation must find it via
  billing.list_refunds and resume WITHOUT a second refund.
- AMBIGUOUS_RETRY_SUCCEEDS (5%): the first call times out and nothing
  was committed; reconciliation's compensating retry succeeds.
- DEFINITE_FAILURE (4%): the billing service cleanly rejects the
  request (not a timeout) -- goes straight to FAILED, never touches
  reconciliation.

A small fraction of cases are also submitted under Role.READ_ONLY
(which lacks billing:write) to produce realistic REJECTED entries for
the Action Explorer, and a mix of Admin approve/reject decisions is
applied to APPROVAL_REQUIRED actions.
"""

from __future__ import annotations

import argparse
import contextlib
import random
from dataclasses import dataclass, field
from datetime import UTC, datetime
from unittest.mock import patch

from app.agent.orchestrator import ApprovalError, resolve_approval, run_case
from app.agent.reconciler import ReconciliationError, reconcile
from app.agent.state import AgentState
from app.audit.db import configure_engine
from app.identity.store import identity_store
from app.integrations.billing_client import BillingTimeoutError
from app.policy.types import Role

# --- documented failure-injection rates (must sum to 1.0) -------------------
RATE_NORMAL = 0.85
RATE_AMBIGUOUS_RESOLVED = 0.06
RATE_AMBIGUOUS_RETRY_SUCCEEDS = 0.05
RATE_DEFINITE_FAILURE = 0.04

RATE_SUBSCRIPTION_CANCELLED = 0.55  # fraction of subscriptions eligible for a refund
RATE_CALLER_IS_READ_ONLY = 0.10  # produces a realistic REJECTED slice
RATE_APPROVAL_GRANTED = 0.90

AGENT_NAMES = ["refund-agent", "entitlement-agent", "case-update-agent"]


@dataclass
class _FakeBillingBackend:
    """Stands in for billing_client for the duration of this script.
    See the module docstring for the category semantics."""

    subscriptions: dict[str, dict] = field(default_factory=dict)
    refunds: list[dict] = field(default_factory=list)
    categories: dict[str, str] = field(default_factory=dict)
    _attempts: dict[str, int] = field(default_factory=dict)
    _refund_seq: int = 0

    def get_subscription(self, subscription_id: str) -> dict:
        return self.subscriptions[subscription_id]

    def issue_refund(self, subscription_id: str, amount_cents: int, reason: str) -> dict:
        category = self.categories.get(subscription_id, "NORMAL")
        attempt = self._attempts.get(subscription_id, 0) + 1
        self._attempts[subscription_id] = attempt

        if category == "DEFINITE_FAILURE":
            raise RuntimeError("billing service returned 400: simulated decline")

        if category == "AMBIGUOUS_RESOLVED" and attempt == 1:
            record = self._commit_refund(subscription_id, amount_cents)
            del record  # committed server-side, but the caller never sees this
            raise BillingTimeoutError("simulated timeout (server actually committed)")

        if category == "AMBIGUOUS_RETRY_SUCCEEDS" and attempt == 1:
            raise BillingTimeoutError("simulated timeout (server never received it)")

        return self._commit_refund(subscription_id, amount_cents)

    def list_refunds(self, subscription_id: str) -> list[dict]:
        return [r for r in self.refunds if r["subscription_id"] == subscription_id]

    def _commit_refund(self, subscription_id: str, amount_cents: int) -> dict:
        self._refund_seq += 1
        record = {
            "refund_id": f"rf_seed_{self._refund_seq}",
            "subscription_id": subscription_id,
            "amount_cents": amount_cents,
            "status": "COMPLETED",
            "created_at": datetime.now(UTC).isoformat(),
        }
        self.refunds.append(record)
        return record


def _pick_category(rng: random.Random) -> str:
    roll = rng.random()
    if roll < RATE_NORMAL:
        return "NORMAL"
    if roll < RATE_NORMAL + RATE_AMBIGUOUS_RESOLVED:
        return "AMBIGUOUS_RESOLVED"
    if roll < RATE_NORMAL + RATE_AMBIGUOUS_RESOLVED + RATE_AMBIGUOUS_RETRY_SUCCEEDS:
        return "AMBIGUOUS_RETRY_SUCCEEDS"
    return "DEFINITE_FAILURE"


def seed(count: int, random_seed: int) -> dict[str, int]:
    """Runs `count` synthetic cases through the real system. Returns a
    plain count-by-outcome summary (facts about what actually happened
    in this run, not a target or a benchmark claim)."""
    configure_engine()
    rng = random.Random(random_seed)  # nosec B311 (deterministic demo data, not crypto)
    backend = _FakeBillingBackend()

    for name in AGENT_NAMES:
        identity_store.issue(name, scope=["billing:read", "billing:write"], ttl_seconds=86400)

    outcomes: dict[str, int] = {}

    with (
        patch("app.integrations.billing_client.get_subscription", backend.get_subscription),
        patch("app.integrations.billing_client.issue_refund", backend.issue_refund),
        patch("app.integrations.billing_client.list_refunds", backend.list_refunds),
    ):
        for i in range(count):
            subscription_id = f"sub_seed_{random_seed}_{i}"
            is_cancelled = rng.random() < RATE_SUBSCRIPTION_CANCELLED
            backend.subscriptions[subscription_id] = {
                "id": subscription_id,
                "customer_id": f"cust_seed_{i}",
                "status": "CANCELLED" if is_cancelled else "ACTIVE",
                "amount_cents": rng.randint(999, 19999),
                "updated_at": datetime.now(UTC).isoformat(),
            }
            if is_cancelled:
                backend.categories[subscription_id] = _pick_category(rng)

            caller_role = Role.READ_ONLY if rng.random() < RATE_CALLER_IS_READ_ONLY else Role.AGENT
            action = run_case(
                case_id=f"seed-case-{random_seed}-{i}",
                subscription_id=subscription_id,
                caller_role=caller_role,
            )

            if action.state == AgentState.APPROVAL_REQUIRED:
                approve = rng.random() < RATE_APPROVAL_GRANTED
                with contextlib.suppress(ApprovalError):
                    action = resolve_approval(action.id, approve=approve, resolver_role=Role.ADMIN)

            if action.state == AgentState.RECONCILIATION_NEEDED:
                with contextlib.suppress(ReconciliationError):
                    action = reconcile(action.id)

            outcomes[action.state.value] = outcomes.get(action.state.value, 0) + 1

    return outcomes


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", type=int, default=300)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    outcomes = seed(args.count, args.seed)
    print(f"Seeded {args.count} synthetic cases (seed={args.seed}). Final-state counts:")
    for state, n in sorted(outcomes.items()):
        print(f"  {state:>22}: {n}")


if __name__ == "__main__":
    main()
