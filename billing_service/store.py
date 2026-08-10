"""
In-memory store for the billing service demo. Genuine state transitions
(ACTIVE -> CANCELLED, refunds recorded against a real subscription) rather
than a stub that always returns 200 — that's the point of this being a
"real" second system rather than a mock.

Swapping this for actual Postgres persistence is straightforward later
(Phase 5-6 territory) but out of scope for Phase 1.
"""

import uuid
from datetime import UTC, datetime

from billing_service.models import RefundResult, Subscription, SubscriptionStatus

_subscriptions: dict[str, Subscription] = {
    "sub_1001": Subscription(
        id="sub_1001",
        customer_id="cust_001",
        customer_name="Priya Sharma",
        customer_email="priya.sharma@example.com",
        status=SubscriptionStatus.ACTIVE,
        amount_cents=4999,
        updated_at=datetime.now(UTC),
    ),
    "sub_1002": Subscription(
        id="sub_1002",
        customer_id="cust_002",
        customer_name="John Smith",
        customer_email="john.smith@example.com",
        status=SubscriptionStatus.CANCELLED,
        amount_cents=9999,
        updated_at=datetime.now(UTC),
    ),
}

_refunds: dict[str, RefundResult] = {}


def get_subscription(subscription_id: str) -> Subscription | None:
    return _subscriptions.get(subscription_id)


def issue_refund(subscription_id: str, amount_cents: int, reason: str) -> RefundResult:
    subscription = _subscriptions.get(subscription_id)
    if subscription is None:
        raise KeyError(f"No such subscription: {subscription_id}")

    refund = RefundResult(
        refund_id=str(uuid.uuid4()),
        subscription_id=subscription_id,
        amount_cents=amount_cents,
        status="COMPLETED",
        created_at=datetime.now(UTC),
    )
    _refunds[refund.refund_id] = refund
    return refund


def list_refunds_for_subscription(subscription_id: str) -> list[RefundResult]:
    return [r for r in _refunds.values() if r.subscription_id == subscription_id]
