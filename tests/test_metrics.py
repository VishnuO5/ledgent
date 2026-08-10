from __future__ import annotations

from unittest.mock import patch

from fastapi.testclient import TestClient

from app.main import app
from app.mcp.registry import registry
from app.observability import metrics as metrics_module

client = TestClient(app)


def test_metrics_endpoint_returns_prometheus_text_format() -> None:
    response = client.get("/metrics")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    # Prometheus exposition format: HELP/TYPE lines precede each metric.
    assert "# HELP" in response.text
    assert "# TYPE" in response.text


def test_running_a_case_increments_state_transition_and_policy_counters() -> None:
    before = metrics_module.POLICY_DECISIONS.labels(decision="APPROVAL_REQUIRED")._value.get()

    with patch.object(registry, "call") as mock_call:
        mock_call.return_value = {
            "id": "sub_metrics_1",
            "status": "CANCELLED",
            "amount_cents": 1500,
        }
        response = client.post(
            "/v1/agent/cases/sync",
            json={
                "case_id": "metrics-case-1",
                "subscription_id": "sub_metrics_1",
                "caller_role": "agent",
            },
        )
    assert response.json()["state"] == "APPROVAL_REQUIRED"

    after = metrics_module.POLICY_DECISIONS.labels(decision="APPROVAL_REQUIRED")._value.get()
    assert after == before + 1

    body = client.get("/metrics").text
    assert "agent_policy_decisions_total" in body
    assert "agent_action_state_transitions_total" in body


def test_idempotency_block_increments_dedicated_counter() -> None:
    """Exercises the same duplicate-execution scenario Phase 5 tests at
    the orchestrator level, but this time asserting the Phase 6 metric
    it should move -- ties the two phases' guarantees together instead
    of only proving each in isolation."""
    from app.agent.models import AgentAction
    from app.agent.orchestrator import execute_action
    from app.agent.state import AgentState
    from app.policy.types import Role

    before = metrics_module.IDEMPOTENCY_BLOCKS._value.get()

    action = AgentAction(case_id="metrics-idem-1")
    action.state = AgentState.APPROVED
    action.proposed_tool = "billing.issue_refund"
    action.proposed_args = {
        "subscription_id": "sub_idem_1",
        "amount_cents": 100,
        "reason": "test",
    }
    action.caller_role = Role.ADMIN

    with patch.object(registry, "call") as mock_call:
        mock_call.return_value = {"refund_id": "rf_metrics_1", "status": "COMPLETED"}
        first = execute_action(action)
    assert first.state == AgentState.SUCCEEDED

    # Re-run the *same* action object through execute_action again -- its
    # idempotency key (action id + tool) is identical, so the second call
    # must be blocked even though state was already SUCCEEDED. We reset
    # state back to APPROVED only to get past the (separate) in-process
    # state guard other tests exercise; the Redis idempotency claim below
    # is what actually stops it either way.
    action.state = AgentState.APPROVED
    second = execute_action(action)
    assert second.state == AgentState.FAILED

    after = metrics_module.IDEMPOTENCY_BLOCKS._value.get()
    assert after == before + 1
