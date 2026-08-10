"""
Phase 9 — tests for the dashboard aggregate read endpoints. Uses the
real FastAPI TestClient against real audit/ledger/identity data produced
by actually running orchestrator code (execute_action, reconcile), the
same as tests/test_reconciliation.py -- not hand-inserted fake rows.
"""

from __future__ import annotations

from unittest.mock import patch

from fastapi.testclient import TestClient

from app.agent.orchestrator import execute_action
from app.agent.reconciler import reconcile
from app.identity.store import identity_store
from app.integrations.billing_client import BillingTimeoutError
from app.main import app
from tests.test_reconciliation import _approved_refund_action

client = TestClient(app)


def _settle_one_clean_refund(subscription_id: str) -> None:
    action = _approved_refund_action(subscription_id)
    with patch(
        "app.integrations.billing_client.issue_refund",
        return_value={
            "refund_id": f"rf_{subscription_id}",
            "subscription_id": subscription_id,
            "amount_cents": 4999,
            "status": "COMPLETED",
            "created_at": "2026-01-01T00:00:00+00:00",
        },
    ):
        execute_action(action)


def _settle_one_reconciled_refund(subscription_id: str) -> None:
    action = _approved_refund_action(subscription_id)
    with patch(
        "app.integrations.billing_client.issue_refund",
        side_effect=BillingTimeoutError("timed out"),
    ):
        execute_action(action)
    already_settled = [
        {"refund_id": "rf_x", "subscription_id": subscription_id, "amount_cents": 4999}
    ]
    with patch("app.integrations.billing_client.list_refunds", return_value=already_settled):
        reconcile(action.id)


def test_dashboard_summary_reflects_real_ledger_state() -> None:
    _settle_one_clean_refund("sub_dash_1")
    _settle_one_reconciled_refund("sub_dash_2")
    identity_store.issue("dash-test-agent", scope=["billing:read"], ttl_seconds=3600)

    response = client.get("/api/dashboard/summary")
    assert response.status_code == 200
    body = response.json()
    assert body["actions_processed"] >= 2
    assert body["verified_outcomes"] >= 2
    assert body["active_agent_identities"] >= 1
    assert 0.0 <= body["divergence_rate"] <= 1.0


def test_list_actions_is_paginated_and_filterable() -> None:
    _settle_one_clean_refund("sub_dash_3")

    response = client.get("/api/actions", params={"limit": 5})
    assert response.status_code == 200
    body = response.json()
    assert body["limit"] == 5
    assert len(body["actions"]) <= 5

    filtered = client.get("/api/actions", params={"state": "SUCCEEDED", "limit": 50})
    assert filtered.status_code == 200
    assert all(a["state"] == "SUCCEEDED" for a in filtered.json()["actions"])


def test_list_actions_rejects_out_of_range_limit() -> None:
    response = client.get("/api/actions", params={"limit": 0})
    assert response.status_code == 422
    response = client.get("/api/actions", params={"limit": 500})
    assert response.status_code == 422


def test_action_evidence_endpoint_returns_the_real_bundle() -> None:
    _settle_one_clean_refund("sub_dash_4")
    action = _approved_refund_action("sub_dash_4")  # same effect_key, just to read evidence

    # Fetch the actual action id from the actions list rather than
    # re-deriving it, since _approved_refund_action always mints a fresh
    # AgentAction id.
    listing = client.get("/api/actions", params={"state": "SUCCEEDED", "limit": 200}).json()
    matching = [a for a in listing["actions"] if a["case_id"] == "case-sub_dash_4"]
    assert matching, "expected the settled action to appear in the actions feed"

    response = client.get(f"/api/actions/{matching[0]['action_id']}/evidence")
    assert response.status_code == 200
    body = response.json()
    assert body["evidence"][0]["tool_name"] == "billing.issue_refund"
    assert body["evidence"][0]["request_hash"] is not None
    del action  # constructed only to keep the effect_key comment honest


def test_evidence_endpoint_404s_for_unknown_action() -> None:
    response = client.get("/api/actions/does-not-exist/evidence")
    assert response.status_code == 404


def test_reconciliation_board_groups_by_status() -> None:
    _settle_one_clean_refund("sub_dash_5")
    _settle_one_reconciled_refund("sub_dash_6")

    response = client.get("/api/reconciliation/board")
    assert response.status_code == 200
    board = response.json()["columns"]
    assert "SETTLED" in board
    assert "RECONCILED" in board
    assert all(isinstance(rows, list) for rows in board.values())


def test_agents_endpoint_lists_issued_identities() -> None:
    identity_store.issue("fleet-test-agent", scope=["billing:write"], ttl_seconds=3600)
    response = client.get("/api/agents")
    assert response.status_code == 200
    names = {row["agent_name"] for row in response.json()["agents"]}
    assert "fleet-test-agent" in names
