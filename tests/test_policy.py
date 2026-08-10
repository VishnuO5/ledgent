from app.mcp import (
    tools as _register_tools,  # noqa: F401  (ensures tools are registered)
)
from app.mcp.registry import registry
from app.policy.engine import evaluate
from app.policy.rbac import can_approve, has_scope
from app.policy.types import PolicyDecision, Role


def test_admin_has_every_scope() -> None:
    for scope in ("salesforce:read", "salesforce:write", "billing:read", "billing:write"):
        assert has_scope(Role.ADMIN, scope)


def test_agent_lacks_salesforce_write_scope() -> None:
    assert not has_scope(Role.AGENT, "salesforce:write")
    assert has_scope(Role.AGENT, "billing:write")


def test_read_only_lacks_any_write_scope() -> None:
    assert not has_scope(Role.READ_ONLY, "salesforce:write")
    assert not has_scope(Role.READ_ONLY, "billing:write")


def test_only_admin_and_approver_can_approve() -> None:
    assert can_approve(Role.ADMIN)
    assert can_approve(Role.APPROVER)
    assert not can_approve(Role.AGENT)
    assert not can_approve(Role.READ_ONLY)


def test_evaluate_rejects_out_of_scope_call() -> None:
    tool = registry.get("salesforce.update_account").metadata
    result = evaluate(tool, caller_role=Role.AGENT)
    assert result.decision == PolicyDecision.REJECT
    assert "lacks required scope" in result.reason


def test_evaluate_requires_approval_for_high_risk_in_scope_call() -> None:
    tool = registry.get("billing.issue_refund").metadata
    result = evaluate(tool, caller_role=Role.AGENT)
    assert result.decision == PolicyDecision.APPROVAL_REQUIRED
    assert "risk_level=HIGH" in result.reason


def test_evaluate_allows_low_risk_in_scope_call() -> None:
    tool = registry.get("billing.get_subscription").metadata
    result = evaluate(tool, caller_role=Role.READ_ONLY)
    assert result.decision == PolicyDecision.ALLOW


def test_evaluate_rejects_before_checking_risk() -> None:
    """A READ_ONLY caller has neither scope nor risk clearance for a
    high-risk write — the result should be REJECT (scope), not
    APPROVAL_REQUIRED (risk), confirming scope is checked first."""
    tool = registry.get("billing.issue_refund").metadata
    result = evaluate(tool, caller_role=Role.READ_ONLY)
    assert result.decision == PolicyDecision.REJECT
