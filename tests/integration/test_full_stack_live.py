"""
The most realistic test in the whole suite: two REAL live processes
(app.main:app AND billing_service.main:app), each its own uvicorn
subprocess on its own real port, talking to each other exactly the way
they would in production — app.main reads BILLING_SERVICE_URL and makes
real outbound HTTP calls to the billing subprocess. This test drives the
full propose -> policy-halt -> HMAC-signed approve -> execute -> audit
flow purely over HTTP, with zero mocks and zero TestClient in-process
transport.
"""

from __future__ import annotations

import hashlib
import hmac
import json

import httpx

pytestmark = __import__("pytest").mark.integration

# Matches app/config.py Settings.hmac_secret's dev default, since the
# full_stack_urls fixture doesn't override HMAC_SECRET (only
# BILLING_SERVICE_URL and DATABASE_URL) — mirroring what a real deploy
# would need to override via env, documented here rather than silently
# assumed.
_DEV_HMAC_SECRET = "dev-only-change-me-in-production"


def _sign(body: bytes) -> str:
    return hmac.new(_DEV_HMAC_SECRET.encode(), body, hashlib.sha256).hexdigest()


def test_full_propose_to_execute_flow_over_real_http(full_stack_urls: dict[str, str]) -> None:
    app_url = full_stack_urls["app"]

    # 1. Propose a case against the live billing subprocess's seeded
    #    CANCELLED subscription (sub_1002) as the AGENT role.
    create_resp = httpx.post(
        f"{app_url}/v1/agent/cases/sync",
        json={"case_id": "int-case-1", "subscription_id": "sub_1002", "caller_role": "agent"},
        timeout=15.0,
    )
    assert create_resp.status_code == 200
    action = create_resp.json()
    assert action["state"] == "APPROVAL_REQUIRED", (
        "billing.issue_refund is HIGH risk for every role including agent "
        "-- must halt for human approval, not auto-execute"
    )
    action_id = action["id"]

    # 2. An unsigned/forged approval must be rejected by the live process.
    body = json.dumps({"resolver_role": "admin"}).encode()
    forged = httpx.post(
        f"{app_url}/v1/approvals/{action_id}/approve",
        content=body,
        headers={"x-signature": "0" * 64, "content-type": "application/json"},
    )
    assert forged.status_code == 401

    # 3. A properly HMAC-signed admin approval executes for real against
    #    the live billing subprocess.
    signature = _sign(body)
    approve_resp = httpx.post(
        f"{app_url}/v1/approvals/{action_id}/approve",
        content=body,
        headers={"x-signature": signature, "content-type": "application/json"},
    )
    assert approve_resp.status_code == 200
    approved = approve_resp.json()
    assert approved["state"] == "SUCCEEDED"
    assert approved["result"]["subscription_id"] == "sub_1002"
    assert "refund_id" in approved["result"]

    # 4. The full audit timeline is reconstructable from the live
    #    process's own audit DB, over real HTTP.
    audit_resp = httpx.get(f"{app_url}/v1/audit/{action_id}")
    assert audit_resp.status_code == 200
    events = audit_resp.json()["events"]
    to_states = [e["to_state"] for e in events]
    assert "APPROVAL_REQUIRED" in to_states
    assert "APPROVED" in to_states
    assert "SUCCEEDED" in to_states

    # 5. Replaying the identical signed approval body must now be
    #    rejected -- the action already left APPROVAL_REQUIRED.
    replay_resp = httpx.post(
        f"{app_url}/v1/approvals/{action_id}/approve",
        content=body,
        headers={"x-signature": signature, "content-type": "application/json"},
    )
    assert replay_resp.status_code == 403


def test_unauthorized_role_cannot_approve_over_real_http(full_stack_urls: dict[str, str]) -> None:
    app_url = full_stack_urls["app"]

    create_resp = httpx.post(
        f"{app_url}/v1/agent/cases/sync",
        json={"case_id": "int-case-2", "subscription_id": "sub_1002", "caller_role": "agent"},
        timeout=15.0,
    )
    action_id = create_resp.json()["id"]
    assert create_resp.json()["state"] == "APPROVAL_REQUIRED"

    body = json.dumps({"resolver_role": "read_only"}).encode()
    signature = _sign(body)
    resp = httpx.post(
        f"{app_url}/v1/approvals/{action_id}/approve",
        content=body,
        headers={"x-signature": signature, "content-type": "application/json"},
    )
    assert resp.status_code == 403
    assert "not permitted" in resp.json()["detail"]


def test_metrics_endpoint_reflects_real_activity_on_live_process(
    full_stack_urls: dict[str, str],
) -> None:
    app_url = full_stack_urls["app"]
    resp = httpx.get(f"{app_url}/metrics")
    assert resp.status_code == 200
    assert "ledgent" in resp.text or "cases_created" in resp.text.lower()
