"""
End-to-end tests for the Phase 3/6 Saga-pattern reconciliation flow
(ADR-0021). Unlike most of the existing test suite, these patch
app.integrations.billing_client directly (not registry.call wholesale)
so the real MCP schema validation and the real ledger/evidence wiring in
execute_action() and reconciler.py both actually run -- these tests are
the honest proof for "walk me through what happens if the billing
service times out mid-write."
"""

from __future__ import annotations

from unittest.mock import patch

import pytest

from app.agent.models import AgentAction
from app.agent.orchestrator import execute_action
from app.agent.reconciler import (
    MAX_RECONCILIATION_ATTEMPTS,
    ReconciliationError,
    reconcile,
)
from app.agent.state import AgentState
from app.integrations.billing_client import BillingTimeoutError
from app.ledger.store import EffectStatus, ledger_store


def _approved_refund_action(subscription_id: str, amount_cents: int = 4999) -> AgentAction:
    action = AgentAction(case_id=f"case-{subscription_id}")
    action.proposed_tool = "billing.issue_refund"
    action.proposed_args = {
        "subscription_id": subscription_id,
        "amount_cents": amount_cents,
        "reason": "test refund",
    }
    action.context["subscription"] = {"id": subscription_id, "status": "CANCELLED"}
    action.state = AgentState.APPROVED
    action.decision_reason = "test fixture"
    return action


def test_timeout_during_execution_routes_to_reconciliation_needed_not_failed() -> None:
    action = _approved_refund_action("sub_recon_1")

    with patch(
        "app.integrations.billing_client.issue_refund",
        side_effect=BillingTimeoutError("billing timed out"),
    ):
        result = execute_action(action)

    assert result.state == AgentState.RECONCILIATION_NEEDED
    row = ledger_store.get_latest("refund:sub_recon_1:4999")
    assert row is not None
    assert row["status"] == EffectStatus.UNKNOWN.value
    assert "billing timed out" in row["error_detail"]


def test_reconcile_resumes_without_double_refund_when_effect_already_settled() -> None:
    """The core dual-write-problem proof: the billing service actually
    committed the refund (the write landed), only the HTTP response was
    lost. Reconciliation must find that on re-check and resume WITHOUT
    calling issue_refund a second time -- a second call here would be a
    duplicate refund."""
    action = _approved_refund_action("sub_recon_2")

    with patch(
        "app.integrations.billing_client.issue_refund",
        side_effect=BillingTimeoutError("billing timed out"),
    ):
        execute_action(action)
    assert action.state == AgentState.RECONCILIATION_NEEDED

    already_settled = [
        {
            "refund_id": "rf_already_landed",
            "subscription_id": "sub_recon_2",
            "amount_cents": 4999,
            "status": "COMPLETED",
        }
    ]
    with (
        patch("app.integrations.billing_client.issue_refund") as mock_issue,
        patch("app.integrations.billing_client.list_refunds", return_value=already_settled),
    ):
        result = reconcile(action.id)
        # The whole point of this test: issue_refund must NEVER be called
        # again once reconciliation confirms the effect already landed.
        mock_issue.assert_not_called()

    assert result.state == AgentState.SUCCEEDED
    assert result.result["refund_id"] == "rf_already_landed"
    row = ledger_store.get_latest("refund:sub_recon_2:4999")
    assert row["status"] == EffectStatus.RECONCILED.value


def test_reconcile_compensates_by_retrying_once_when_nothing_landed() -> None:
    action = _approved_refund_action("sub_recon_3")

    with patch(
        "app.integrations.billing_client.issue_refund",
        side_effect=BillingTimeoutError("billing timed out"),
    ):
        execute_action(action)
    assert action.state == AgentState.RECONCILIATION_NEEDED

    with (
        patch("app.integrations.billing_client.list_refunds", return_value=[]),
        patch(
            "app.integrations.billing_client.issue_refund",
            return_value={
                "refund_id": "rf_retry_succeeded",
                "subscription_id": "sub_recon_3",
                "amount_cents": 4999,
                "status": "COMPLETED",
                "created_at": "2026-01-01T00:00:00+00:00",
            },
        ),
    ):
        result = reconcile(action.id)

    assert result.state == AgentState.SUCCEEDED
    assert result.result["refund_id"] == "rf_retry_succeeded"
    row = ledger_store.get_latest("refund:sub_recon_3:4999")
    assert row["status"] == EffectStatus.RECONCILED.value
    assert row["attempt"] == 2  # original attempt + the compensating retry


def test_reconcile_stays_ambiguous_when_retry_also_times_out() -> None:
    action = _approved_refund_action("sub_recon_4")

    with patch(
        "app.integrations.billing_client.issue_refund",
        side_effect=BillingTimeoutError("billing timed out"),
    ):
        execute_action(action)

    with (
        patch("app.integrations.billing_client.list_refunds", return_value=[]),
        patch(
            "app.integrations.billing_client.issue_refund",
            side_effect=BillingTimeoutError("timed out again"),
        ),
    ):
        result = reconcile(action.id)

    assert result.state == AgentState.RECONCILIATION_NEEDED
    row = ledger_store.get_latest("refund:sub_recon_4:4999")
    assert row["status"] == EffectStatus.UNKNOWN.value
    assert row["attempt"] == 2


def test_reconcile_escalates_after_exhausting_attempts() -> None:
    action = _approved_refund_action("sub_recon_5")

    with patch(
        "app.integrations.billing_client.issue_refund",
        side_effect=BillingTimeoutError("timed out"),
    ):
        execute_action(action)

    # Drive it through repeated ambiguous retries up to the cap.
    for _ in range(MAX_RECONCILIATION_ATTEMPTS - 1):
        with (
            patch("app.integrations.billing_client.list_refunds", return_value=[]),
            patch(
                "app.integrations.billing_client.issue_refund",
                side_effect=BillingTimeoutError("timed out again"),
            ),
        ):
            result = reconcile(action.id)
        assert result.state == AgentState.RECONCILIATION_NEEDED

    # One more sweep at the cap: must escalate rather than retry forever.
    with patch("app.integrations.billing_client.list_refunds", return_value=[]):
        result = reconcile(action.id)

    assert result.state == AgentState.FAILED
    assert "manual investigation required" in result.audit_trail[-1].detail
    row = ledger_store.get_latest("refund:sub_recon_5:4999")
    assert row["status"] == EffectStatus.ESCALATED.value


def test_reconcile_escalates_when_recheck_itself_fails() -> None:
    action = _approved_refund_action("sub_recon_6")
    with patch(
        "app.integrations.billing_client.issue_refund",
        side_effect=BillingTimeoutError("timed out"),
    ):
        execute_action(action)

    with patch(
        "app.integrations.billing_client.list_refunds",
        side_effect=RuntimeError("billing service unreachable"),
    ):
        result = reconcile(action.id)

    assert result.state == AgentState.FAILED
    assert "could not re-check billing state" in result.audit_trail[-1].detail


def test_reconcile_rejects_action_not_awaiting_reconciliation() -> None:
    action = _approved_refund_action("sub_recon_7")
    with patch(
        "app.integrations.billing_client.issue_refund",
        return_value={
            "refund_id": "rf_clean",
            "subscription_id": "sub_recon_7",
            "amount_cents": 4999,
            "status": "COMPLETED",
            "created_at": "2026-01-01T00:00:00+00:00",
        },
    ):
        execute_action(action)
    assert action.state == AgentState.SUCCEEDED

    with pytest.raises(ReconciliationError):
        reconcile(action.id)


def test_a_clean_definite_failure_still_goes_straight_to_failed() -> None:
    """A non-ambiguous error (e.g. the billing service actively refusing
    the request) must NOT be routed through reconciliation at all --
    only genuinely ambiguous outcomes should ever reach
    RECONCILIATION_NEEDED."""
    action = _approved_refund_action("sub_recon_8")
    with patch(
        "app.integrations.billing_client.issue_refund",
        side_effect=RuntimeError("billing service returned 400: invalid subscription"),
    ):
        result = execute_action(action)

    assert result.state == AgentState.FAILED
    row = ledger_store.get_latest("refund:sub_recon_8:4999")
    assert row["status"] == EffectStatus.FAILED.value
