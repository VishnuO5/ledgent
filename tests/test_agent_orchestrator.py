from unittest.mock import patch

import pytest

from app.agent.models import AgentAction
from app.agent.orchestrator import (
    ApprovalError,
    evaluate_and_propose,
    execute_action,
    resolve_approval,
    run_case,
)
from app.agent.state import AgentState, InvalidTransitionError, validate_transition
from app.agent.store import action_store
from app.mcp.registry import registry
from app.policy.types import Role


def test_valid_transition_does_not_raise() -> None:
    validate_transition(AgentState.CREATED, AgentState.CONTEXT_GATHERING)


def test_invalid_transition_raises() -> None:
    with pytest.raises(InvalidTransitionError):
        validate_transition(AgentState.CREATED, AgentState.EXECUTING)


def test_run_case_as_agent_halts_for_approval_on_high_risk_tool() -> None:
    """billing.issue_refund is HIGH risk, and Role.AGENT does have
    billing:write scope, so this should reach APPROVAL_REQUIRED — not a
    scope rejection."""
    with patch.object(registry, "call") as mock_call:
        mock_call.return_value = {
            "id": "sub_1001",
            "customer_id": "cust_001",
            "status": "CANCELLED",
            "amount_cents": 4999,
        }
        action = run_case(case_id="case-1", subscription_id="sub_1001", caller_role=Role.AGENT)

    assert action.state == AgentState.APPROVAL_REQUIRED
    assert action.proposed_tool == "billing.issue_refund"
    assert action.caller_role == Role.AGENT
    assert "risk_level=HIGH" in action.decision_reason


def test_run_case_as_read_only_is_rejected_on_scope_not_risk() -> None:
    """Role.READ_ONLY doesn't have billing:write at all, so this should be
    a flat scope REJECT — it should never reach the risk check."""
    with patch.object(registry, "call") as mock_call:
        mock_call.return_value = {
            "id": "sub_1001",
            "customer_id": "cust_001",
            "status": "CANCELLED",
            "amount_cents": 4999,
        }
        action = run_case(case_id="case-2", subscription_id="sub_1001", caller_role=Role.READ_ONLY)

    assert action.state == AgentState.REJECTED
    assert "lacks required scope" in action.decision_reason


def test_run_case_active_subscription_takes_no_action() -> None:
    with patch.object(registry, "call") as mock_call:
        mock_call.return_value = {
            "id": "sub_1001",
            "customer_id": "cust_001",
            "status": "ACTIVE",
            "amount_cents": 4999,
        }
        action = run_case(case_id="case-3", subscription_id="sub_1001")

    assert action.state == AgentState.FAILED
    assert action.proposed_tool is None


def test_evaluate_and_propose_low_risk_tool_auto_executes() -> None:
    """billing.get_subscription is LOW risk and every role except
    READ_ONLY... actually READ_ONLY has billing:read too, so this should
    ALLOW and execute immediately without stopping for approval."""
    action = AgentAction(case_id="case-4")
    action.state = AgentState.REASONING

    with patch.object(registry, "call") as mock_call:
        mock_call.return_value = {"id": "sub_1001", "status": "ACTIVE", "amount_cents": 4999}
        result = evaluate_and_propose(
            action,
            tool_name="billing.get_subscription",
            tool_args={"subscription_id": "sub_1001"},
            caller_role=Role.READ_ONLY,
        )

    assert result.state == AgentState.SUCCEEDED
    assert result.result == {"id": "sub_1001", "status": "ACTIVE", "amount_cents": 4999}


def test_full_approval_flow_admin_approves_and_action_executes() -> None:
    with patch.object(registry, "call") as mock_call:
        mock_call.return_value = {
            "id": "sub_1001",
            "customer_id": "cust_001",
            "status": "CANCELLED",
            "amount_cents": 4999,
        }
        pending = run_case(case_id="case-5", subscription_id="sub_1001", caller_role=Role.AGENT)

    assert pending.state == AgentState.APPROVAL_REQUIRED
    assert action_store.get(pending.id) is not None

    with patch.object(registry, "call") as mock_call:
        mock_call.return_value = {"refund_id": "rf_123", "status": "COMPLETED"}
        resolved = resolve_approval(pending.id, approve=True, resolver_role=Role.ADMIN)

    assert resolved.state == AgentState.SUCCEEDED
    assert resolved.result == {"refund_id": "rf_123", "status": "COMPLETED"}


def test_full_rejection_flow_approver_rejects_action() -> None:
    with patch.object(registry, "call") as mock_call:
        mock_call.return_value = {
            "id": "sub_1001",
            "customer_id": "cust_001",
            "status": "CANCELLED",
            "amount_cents": 4999,
        }
        pending = run_case(case_id="case-6", subscription_id="sub_1001", caller_role=Role.AGENT)

    resolved = resolve_approval(pending.id, approve=False, resolver_role=Role.APPROVER)
    assert resolved.state == AgentState.REJECTED


def test_read_only_role_cannot_resolve_approvals() -> None:
    with patch.object(registry, "call") as mock_call:
        mock_call.return_value = {
            "id": "sub_1001",
            "customer_id": "cust_001",
            "status": "CANCELLED",
            "amount_cents": 4999,
        }
        pending = run_case(case_id="case-7", subscription_id="sub_1001", caller_role=Role.AGENT)

    with pytest.raises(ApprovalError):
        resolve_approval(pending.id, approve=True, resolver_role=Role.READ_ONLY)


def test_resolving_unknown_action_raises_key_error() -> None:
    with pytest.raises(KeyError):
        resolve_approval("does-not-exist", approve=True, resolver_role=Role.ADMIN)


def test_resolving_action_not_awaiting_approval_raises() -> None:
    with patch.object(registry, "call") as mock_call:
        mock_call.return_value = {
            "id": "sub_1001",
            "customer_id": "cust_001",
            "status": "ACTIVE",
            "amount_cents": 4999,
        }
        action = run_case(case_id="case-8", subscription_id="sub_1001")

    assert action.state == AgentState.FAILED
    with pytest.raises(ApprovalError):
        resolve_approval(action.id, approve=True, resolver_role=Role.ADMIN)


def test_idempotency_check_blocks_second_execution_even_if_state_guard_bypassed() -> None:
    """This proves the deeper protection independently of
    resolve_approval's own state check: even if execute_action were
    somehow called twice for the same action (e.g. two racing threads that
    both passed the state check before either wrote a new state), the
    atomic Redis claim only lets one of them actually call the tool."""
    action = AgentAction(case_id="case-9")
    action.proposed_tool = "billing.get_subscription"
    action.proposed_args = {"subscription_id": "sub_1001"}
    action.state = AgentState.APPROVED

    with patch.object(registry, "call") as mock_call:
        mock_call.return_value = {"id": "sub_1001", "status": "ACTIVE"}
        first = execute_action(action)
    assert first.state == AgentState.SUCCEEDED

    # Manually reset state to simulate a second, racing call reaching
    # execute_action with the same action id and tool.
    action.state = AgentState.APPROVED
    with patch.object(registry, "call") as mock_call:
        mock_call.return_value = {"id": "sub_1001", "status": "ACTIVE"}
        second = execute_action(action)

    assert second.state == AgentState.FAILED
    assert "duplicate" in second.audit_trail[-1].detail.lower()
