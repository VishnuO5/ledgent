"""
Phase 1 (ADR-0021) + Phase 2 (ADR-0022) integration coverage: exercises
the REAL registry.call() path (not a blanket `patch.object(registry,
"call")` like tests/test_agent_orchestrator.py uses) so that agent
identity binding, schema pinning, and the notification follow-on effect
are all actually exercised end to end — only the HTTP boundary
(billing_service / notification_service) is mocked.
"""

from __future__ import annotations

from unittest.mock import patch

from app.agent.models import AgentAction
from app.agent.orchestrator import execute_action
from app.agent.state import AgentState


def _mock_response(json_body: dict) -> object:
    class _Resp:
        status_code = 200

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict:
            return json_body

    return _Resp()


def _dispatching_post(billing_response: object, notification_response):
    """billing_client and notification_client both do `import httpx` and
    call `httpx.post(...)` — that's the SAME module-level `httpx.post`
    attribute for both (Python modules are singletons), so a single
    patch of `httpx.post`, dispatching on the request URL, is the
    correct way to give each downstream call its own mocked response or
    failure — two separate `patch("...module.httpx.post")` calls would
    silently collide, since the second one wins for both call sites."""

    def _side_effect(url: str, *args, **kwargs):
        if "/refunds" in url:
            return billing_response
        if "/notifications/" in url:
            if isinstance(notification_response, Exception):
                raise notification_response
            return notification_response
        raise AssertionError(f"Unexpected POST url in test: {url}")

    return _side_effect


def test_successful_refund_triggers_a_downstream_notification_call() -> None:
    """A single agent-issued refund intent should produce writes against
    BOTH downstream systems: billing (the refund itself) and notification
    (the receipt) — this is Phase 1's 'second downstream system' proven
    through the real orchestrator flow, not asserted in isolation."""
    action = AgentAction(case_id="case-notif-1")
    action.proposed_tool = "billing.issue_refund"
    action.proposed_args = {
        "subscription_id": "sub_1001",
        "amount_cents": 4999,
        "reason": "Refund proposed by agent for cancelled subscription",
    }
    action.context["subscription"] = {
        "id": "sub_1001",
        "customer_id": "cust_001",
        "customer_name": "Priya Sharma",
        "customer_email": "priya.sharma@example.com",
        "status": "CANCELLED",
        "amount_cents": 4999,
    }
    action.state = AgentState.APPROVED

    billing_resp = _mock_response(
        {
            "refund_id": "rf_123",
            "subscription_id": "sub_1001",
            "amount_cents": 4999,
            "status": "COMPLETED",
            "created_at": "2026-01-01T00:00:00Z",
        }
    )
    notify_resp = _mock_response(
        {
            "notification_id": "nt_456",
            "subscription_id": "sub_1001",
            "channel": "EMAIL",
            "status": "SENT",
            "sent_at": "2026-01-01T00:00:01Z",
        }
    )

    with patch("httpx.post") as mock_post:
        mock_post.side_effect = _dispatching_post(billing_resp, notify_resp)
        result = execute_action(action)

    assert result.state == AgentState.SUCCEEDED
    assert mock_post.call_count == 2

    urls_called = [c.args[0] for c in mock_post.call_args_list]
    assert any("/refunds" in u for u in urls_called)
    assert any("/notifications/" in u for u in urls_called)

    notify_call = next(c for c in mock_post.call_args_list if "/notifications/" in c.args[0])
    assert notify_call.kwargs["json"]["customer_email"] == "priya.sharma@example.com"
    assert notify_call.kwargs["json"]["subscription_id"] == "sub_1001"


def test_notification_failure_does_not_fail_the_already_succeeded_refund() -> None:
    """The refund action has already reached its own terminal SUCCEEDED
    state before the notification fires — a downstream notification
    outage must not flip a real, completed refund back to FAILED. See
    _notify_downstream_of_refund's docstring for why this is
    deliberately best-effort rather than atomic in Phase 1."""
    action = AgentAction(case_id="case-notif-2")
    action.proposed_tool = "billing.issue_refund"
    action.proposed_args = {
        "subscription_id": "sub_1001",
        "amount_cents": 4999,
        "reason": "test",
    }
    action.context["subscription"] = {
        "customer_name": "Priya Sharma",
        "customer_email": "priya.sharma@example.com",
    }
    action.state = AgentState.APPROVED

    billing_resp = _mock_response(
        {
            "refund_id": "rf_123",
            "subscription_id": "sub_1001",
            "amount_cents": 4999,
            "status": "COMPLETED",
            "created_at": "2026-01-01T00:00:00Z",
        }
    )

    with patch("httpx.post") as mock_post:
        mock_post.side_effect = _dispatching_post(
            billing_resp, RuntimeError("notification_service unreachable")
        )
        result = execute_action(action)

    assert result.state == AgentState.SUCCEEDED
    assert result.result["refund_id"] == "rf_123"


def test_missing_customer_contact_details_skips_notification_without_error() -> None:
    action = AgentAction(case_id="case-notif-3")
    action.proposed_tool = "billing.issue_refund"
    action.proposed_args = {
        "subscription_id": "sub_1001",
        "amount_cents": 4999,
        "reason": "test",
    }
    action.context["subscription"] = {"status": "CANCELLED"}  # no email/name on file
    action.state = AgentState.APPROVED

    billing_resp = _mock_response(
        {
            "refund_id": "rf_123",
            "subscription_id": "sub_1001",
            "amount_cents": 4999,
            "status": "COMPLETED",
            "created_at": "2026-01-01T00:00:00Z",
        }
    )

    with patch("httpx.post") as mock_post:
        mock_post.side_effect = _dispatching_post(
            billing_resp, AssertionError("should not be called")
        )
        result = execute_action(action)

    assert result.state == AgentState.SUCCEEDED
    assert mock_post.call_count == 1  # only the refund call, notification skipped
