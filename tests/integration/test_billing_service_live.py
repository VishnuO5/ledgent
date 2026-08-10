"""
Real integration tests: a live billing_service uvicorn subprocess (see
../conftest.py), hit over a real HTTP socket with httpx. No mocking —
this is the same "genuine state transitions, not a stub that always
returns 200" second system the Phase 1 plan called for, now actually
exercised as a live process instead of only ever imported in-process.
"""

from __future__ import annotations

import httpx

pytestmark = __import__("pytest").mark.integration


def test_health_check_on_live_process(billing_service_url: str) -> None:
    resp = httpx.get(f"{billing_service_url}/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def test_get_known_subscription_returns_real_seed_data(billing_service_url: str) -> None:
    resp = httpx.get(f"{billing_service_url}/subscriptions/sub_1002")
    assert resp.status_code == 200
    body = resp.json()
    assert body["id"] == "sub_1002"
    assert body["status"] == "CANCELLED"
    assert body["amount_cents"] == 9999


def test_get_unknown_subscription_returns_real_404(billing_service_url: str) -> None:
    """Not a stub that always returns 200 — a genuinely unknown id gets a
    genuine 404 from the live process."""
    resp = httpx.get(f"{billing_service_url}/subscriptions/does-not-exist")
    assert resp.status_code == 404


def test_issue_refund_against_live_process_creates_real_state(billing_service_url: str) -> None:
    resp = httpx.post(
        f"{billing_service_url}/refunds",
        json={"subscription_id": "sub_1002", "amount_cents": 9999, "reason": "integration test"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["subscription_id"] == "sub_1002"
    assert body["amount_cents"] == 9999
    assert body["status"] == "COMPLETED"
    assert "refund_id" in body


def test_refund_against_unknown_subscription_returns_real_404(billing_service_url: str) -> None:
    resp = httpx.post(
        f"{billing_service_url}/refunds",
        json={"subscription_id": "does-not-exist", "amount_cents": 100, "reason": "x"},
    )
    assert resp.status_code == 404
