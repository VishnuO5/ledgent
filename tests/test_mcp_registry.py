from unittest.mock import patch

import pytest

from app.mcp import (
    tools as _register_tools,  # noqa: F401  (ensures tools are registered)
)
from app.mcp.registry import registry
from app.mcp.types import RiskLevel


def test_all_expected_tools_are_registered() -> None:
    names = {t.name for t in registry.list_tools()}
    assert names == {
        "salesforce.get_account",
        "salesforce.update_account",
        "billing.get_subscription",
        "billing.issue_refund",
        # Phase 3/6 addition (ADR-0021): the reconciliation compensator's
        # "re-check billing state first" read.
        "billing.list_refunds",
        "notification.send_receipt",
    }


def test_write_tools_are_high_risk() -> None:
    assert registry.get("salesforce.update_account").metadata.risk_level == RiskLevel.HIGH
    assert registry.get("billing.issue_refund").metadata.risk_level == RiskLevel.HIGH


def test_read_tools_are_low_risk() -> None:
    assert registry.get("salesforce.get_account").metadata.risk_level == RiskLevel.LOW
    assert registry.get("billing.get_subscription").metadata.risk_level == RiskLevel.LOW


def test_unknown_tool_raises_key_error() -> None:
    with pytest.raises(KeyError):
        registry.get("does.not.exist")


def test_double_registration_raises_value_error() -> None:
    tool = registry.get("billing.get_subscription")
    with pytest.raises(ValueError):
        registry.register(tool.metadata, tool.handler)


@patch("app.integrations.billing_client.httpx.get")
def test_call_billing_get_subscription_through_registry(mock_get) -> None:
    mock_get.return_value.status_code = 200
    mock_get.return_value.raise_for_status = lambda: None
    mock_get.return_value.json.return_value = {
        "id": "sub_1001",
        "customer_id": "cust_001",
        "status": "ACTIVE",
        "amount_cents": 4999,
        "updated_at": "2026-01-01T00:00:00Z",
    }

    result = registry.call("billing.get_subscription", subscription_id="sub_1001")
    assert result["id"] == "sub_1001"
    assert result["status"] == "ACTIVE"
