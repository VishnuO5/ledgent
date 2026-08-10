"""
In-memory store for the notification service demo. Same pattern as
billing_service/store.py (ADR-0021): genuine state recorded per send
(a real notification row with a real id and timestamp), not a stub
that always returns 200 with nothing behind it. Swapping this for a
real email provider (Postgres-backed) is straightforward later — out
of scope for Phase 1, same boundary billing_service already draws.
"""

import uuid
from datetime import UTC, datetime

from notification_service.models import (
    NotificationChannel,
    NotificationStatus,
    SendReceiptRequest,
    SendReceiptResult,
)

_notifications: dict[str, SendReceiptResult] = {}


def send_receipt(request: SendReceiptRequest) -> SendReceiptResult:
    result = SendReceiptResult(
        notification_id=str(uuid.uuid4()),
        subscription_id=request.subscription_id,
        channel=NotificationChannel.EMAIL,
        status=NotificationStatus.SENT,
        sent_at=datetime.now(UTC),
    )
    _notifications[result.notification_id] = result
    return result


def list_notifications_for_subscription(subscription_id: str) -> list[SendReceiptResult]:
    return [n for n in _notifications.values() if n.subscription_id == subscription_id]
