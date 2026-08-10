"""
HTTP client for the notification service (notification_service/), which
runs as a separate process representing a real third-party system — the
Phase 1 "second downstream system" (see
adr/0021-notification-service-integration.md). MCP tools call through
this client rather than importing notification_service directly, for the
same reason app/integrations/billing_client.py does: importing it
directly would quietly turn a "real second system" back into an internal
function call.
"""

from __future__ import annotations

from typing import Any

import httpx

from app.config import settings


class NotificationClientError(RuntimeError):
    """Raised when the notification service call fails or is unreachable."""


def send_receipt(
    subscription_id: str,
    customer_email: str,
    customer_name: str,
    amount_cents: int,
    reason: str,
) -> dict[str, Any]:
    url = f"{settings.notification_service_url}/notifications/receipt"
    payload = {
        "subscription_id": subscription_id,
        "customer_email": customer_email,
        "customer_name": customer_name,
        "amount_cents": amount_cents,
        "reason": reason,
    }
    try:
        response = httpx.post(url, json=payload, timeout=10.0)
        response.raise_for_status()
        return response.json()
    except httpx.HTTPStatusError as exc:
        raise NotificationClientError(
            f"Notification service returned {exc.response.status_code}: {exc.response.text}"
        ) from exc
    except httpx.RequestError as exc:
        raise NotificationClientError(f"Notification service unreachable: {exc}") from exc
