import json
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.config import settings
from app.main import app
from app.mcp.registry import registry
from app.security.hmac_verify import sign_payload

client = TestClient(app)


def _create_pending_action() -> str:
    with patch.object(registry, "call") as mock_call:
        mock_call.return_value = {
            "id": "sub_1001",
            "customer_id": "cust_001",
            "customer_name": "John Smith",
            "customer_email": "john.smith@example.com",
            "status": "CANCELLED",
            "amount_cents": 4999,
        }
        response = client.post(
            "/v1/agent/cases/sync",
            json={"case_id": "api-1", "subscription_id": "sub_1001", "caller_role": "agent"},
        )
    body = response.json()
    assert body["state"] == "APPROVAL_REQUIRED"
    return body["id"]


def test_approve_without_signature_header_is_rejected() -> None:
    action_id = _create_pending_action()
    response = client.post(f"/v1/approvals/{action_id}/approve", json={"resolver_role": "admin"})
    assert response.status_code == 422  # missing required X-Signature header


def test_approve_with_invalid_signature_is_rejected() -> None:
    action_id = _create_pending_action()
    body = json.dumps({"resolver_role": "admin"}).encode()
    response = client.post(
        f"/v1/approvals/{action_id}/approve",
        content=body,
        headers={"Content-Type": "application/json", "X-Signature": "0" * 64},
    )
    assert response.status_code == 401


def test_approve_with_valid_signature_succeeds() -> None:
    action_id = _create_pending_action()
    body = json.dumps({"resolver_role": "admin"}).encode()
    signature = sign_payload(body)

    with patch.object(registry, "call") as mock_call:
        mock_call.return_value = {"refund_id": "rf_1", "status": "COMPLETED"}
        response = client.post(
            f"/v1/approvals/{action_id}/approve",
            content=body,
            headers={"Content-Type": "application/json", "X-Signature": signature},
        )

    assert response.status_code == 200
    assert response.json()["state"] == "SUCCEEDED"


def test_replayed_approval_is_blocked_by_idempotency() -> None:
    """Even with a valid signature, delivering the exact same approval
    twice must not execute the tool call twice."""
    action_id = _create_pending_action()
    body = json.dumps({"resolver_role": "admin"}).encode()
    signature = sign_payload(body)

    with patch.object(registry, "call") as mock_call:
        mock_call.return_value = {"refund_id": "rf_1", "status": "COMPLETED"}
        first = client.post(
            f"/v1/approvals/{action_id}/approve",
            content=body,
            headers={"Content-Type": "application/json", "X-Signature": signature},
        )
    assert first.status_code == 200
    assert first.json()["state"] == "SUCCEEDED"

    # Second delivery of the same signed payload: resolve_approval's own
    # state guard now catches this (state is no longer APPROVAL_REQUIRED),
    # which is itself a correctness property worth asserting explicitly.
    second = client.post(
        f"/v1/approvals/{action_id}/approve",
        content=body,
        headers={"Content-Type": "application/json", "X-Signature": signature},
    )
    assert second.status_code == 403
    assert settings.hmac_secret  # sanity: secret is actually configured
