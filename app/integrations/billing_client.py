"""
HTTP client for the billing service (billing_service/), which runs as a
separate process representing a real third-party system. MCP tools call
through this client rather than importing billing_service directly — doing
that would quietly turn a "real second system" back into an internal
function call, which defeats the point of Phase 1.
"""

from __future__ import annotations

from typing import Any

import httpx

from app.config import settings


class BillingClientError(RuntimeError):
    """Raised when the billing service call fails or is unreachable."""


class BillingTimeoutError(BillingClientError):
    """
    Raised specifically when the HTTP call to the billing service times
    out (httpx.TimeoutException), as distinct from every other
    BillingClientError case.

    This distinction is Phase 3/6's entire premise: a 4xx/5xx response,
    or a connection actively refused, is a DEFINITE outcome — nothing
    was applied, or the billing service explicitly rejected the request,
    and it is safe to treat as a plain failure. A timeout is NOT a
    definite outcome — the request may have reached the billing service
    and been fully processed there, with only the response lost in
    transit. Collapsing both into one generic exception (as the original
    `except httpx.RequestError` branch did) is exactly the bug this type
    exists to fix: it made every network failure look equally safe to
    retry, when a lost response after a real write is the one case where
    a blind retry can double-apply an effect (e.g. a second refund). See
    app/agent/reconciler.py and ADR-0021.
    """


def get_subscription(subscription_id: str) -> dict[str, Any]:
    url = f"{settings.billing_service_url}/subscriptions/{subscription_id}"
    try:
        response = httpx.get(url, timeout=10.0)
        response.raise_for_status()
        return response.json()
    except httpx.TimeoutException as exc:
        raise BillingTimeoutError(f"Billing service timed out: {exc}") from exc
    except httpx.HTTPStatusError as exc:
        raise BillingClientError(
            f"Billing service returned {exc.response.status_code}: {exc.response.text}"
        ) from exc
    except httpx.RequestError as exc:
        raise BillingClientError(f"Billing service unreachable: {exc}") from exc


def issue_refund(subscription_id: str, amount_cents: int, reason: str) -> dict[str, Any]:
    url = f"{settings.billing_service_url}/refunds"
    payload = {"subscription_id": subscription_id, "amount_cents": amount_cents, "reason": reason}
    try:
        response = httpx.post(url, json=payload, timeout=10.0)
        response.raise_for_status()
        return response.json()
    except httpx.TimeoutException as exc:
        # The most important line in this file: a timeout here means the
        # billing service MAY have already committed the refund. Do NOT
        # collapse this into BillingClientError -- the caller (Phase
        # 3/6's execute_action) branches on this specific type to route
        # into RECONCILIATION_NEEDED instead of a blind FAILED/retry.
        raise BillingTimeoutError(f"Billing service timed out issuing refund: {exc}") from exc
    except httpx.HTTPStatusError as exc:
        raise BillingClientError(
            f"Billing service returned {exc.response.status_code}: {exc.response.text}"
        ) from exc
    except httpx.RequestError as exc:
        raise BillingClientError(f"Billing service unreachable: {exc}") from exc


def list_refunds(subscription_id: str) -> list[dict[str, Any]]:
    """Re-reads the billing service's own record of refunds for a
    subscription. This is the "re-check billing state first" step the
    Saga-pattern compensator (app/agent/reconciler.py) uses to find out
    whether an ambiguous refund attempt actually landed, instead of
    blindly retrying or blindly giving up."""
    url = f"{settings.billing_service_url}/refunds"
    try:
        response = httpx.get(url, params={"subscription_id": subscription_id}, timeout=10.0)
        response.raise_for_status()
        return response.json()
    except httpx.TimeoutException as exc:
        raise BillingTimeoutError(f"Billing service timed out listing refunds: {exc}") from exc
    except httpx.HTTPStatusError as exc:
        raise BillingClientError(
            f"Billing service returned {exc.response.status_code}: {exc.response.text}"
        ) from exc
    except httpx.RequestError as exc:
        raise BillingClientError(f"Billing service unreachable: {exc}") from exc
