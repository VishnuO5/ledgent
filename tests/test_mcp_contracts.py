"""
Phase 7 contract tests, the tier the project plan names explicitly:
"contract tests on MCP tool schemas." Phases 0-6 never actually attached
input_schema/output_schema to ToolMetadata (see app/mcp/schemas.py's
docstring for the honest account of that gap and how Phase 7 closes it),
so this file is what makes that metadata mean something: every
registered tool's input_schema rejects a call that doesn't match it
BEFORE the handler runs, and its output_schema is asserted against the
handler's real return value.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from app.mcp import (
    tools as _register_tools,  # noqa: F401  (ensures tools are registered)
)
from app.mcp.registry import ToolContractError, registry


def test_every_registered_tool_declares_both_schemas() -> None:
    """The metadata isn't decorative — every tool must actually carry a
    non-empty input_schema and output_schema, not just the four
    risk/scope/PII/reversibility fields Phase 4 introduced."""
    for tool in registry.list_tools():
        assert tool.input_schema, f"{tool.name} has no input_schema"
        assert tool.output_schema, f"{tool.name} has no output_schema"
        assert tool.input_schema.get("type") == "object"
        assert tool.output_schema.get("type") == "object"


def test_billing_get_subscription_input_rejects_missing_required_field() -> None:
    """Calling with no subscription_id at all must fail the input
    contract before any HTTP call to the billing service is attempted."""
    with patch("app.integrations.billing_client.httpx.get") as mock_get:
        with pytest.raises(ToolContractError, match="input_schema"):
            registry.call("billing.get_subscription")
        mock_get.assert_not_called()


def test_billing_issue_refund_input_rejects_wrong_type() -> None:
    """amount_cents must be an integer > 0 per BillingIssueRefundInput —
    a string amount must be rejected by the contract, not silently
    coerced or passed through to the handler."""
    with patch("app.integrations.billing_client.httpx.post") as mock_post:
        with pytest.raises(ToolContractError):
            registry.call(
                "billing.issue_refund",
                subscription_id="sub_1001",
                amount_cents="not-a-number",
                reason="test",
            )
        mock_post.assert_not_called()


def test_billing_issue_refund_input_rejects_non_positive_amount() -> None:
    """amount_cents must be > 0 (Field(gt=0)) — a zero or negative refund
    is a malformed call, not a valid edge case, and should be caught by
    the contract rather than reaching the billing service."""
    with patch("app.integrations.billing_client.httpx.post") as mock_post:
        with pytest.raises(ToolContractError):
            registry.call(
                "billing.issue_refund",
                subscription_id="sub_1001",
                amount_cents=0,
                reason="test",
            )
        mock_post.assert_not_called()


def test_billing_get_subscription_valid_call_passes_both_schemas() -> None:
    with patch("app.integrations.billing_client.httpx.get") as mock_get:
        mock_get.return_value.status_code = 200
        mock_get.return_value.raise_for_status = lambda: None
        mock_get.return_value.json.return_value = {
            "id": "sub_1001",
            "customer_id": "cust_001",
            "customer_name": "John Smith",  # extra field, not in the contract
            "customer_email": "john@example.com",  # extra field, not in the contract
            "status": "ACTIVE",
            "amount_cents": 4999,
            "updated_at": "2026-01-01T00:00:00Z",
        }
        result = registry.call("billing.get_subscription", subscription_id="sub_1001")
        assert result["status"] == "ACTIVE"


def test_billing_get_subscription_output_missing_required_field_is_caught() -> None:
    """If the billing service ever returns a payload missing a field this
    project's contract promises callers, that's a genuine contract
    violation worth surfacing loudly — not something that should quietly
    propagate a KeyError three layers up in the orchestrator."""
    with patch("app.integrations.billing_client.httpx.get") as mock_get:
        mock_get.return_value.status_code = 200
        mock_get.return_value.raise_for_status = lambda: None
        mock_get.return_value.json.return_value = {
            "id": "sub_1001",
            "customer_id": "cust_001",
            # "status" deliberately omitted
            "amount_cents": 4999,
            "updated_at": "2026-01-01T00:00:00Z",
        }
        with pytest.raises(ToolContractError, match="output_schema"):
            registry.call("billing.get_subscription", subscription_id="sub_1001")


def test_salesforce_get_account_output_allows_real_salesforce_extra_fields() -> None:
    """A real Salesforce REST response includes an `attributes` block and
    every custom field on the org — the output contract only commits to
    Id/Name, so extra real-world fields must NOT be rejected."""
    with patch("app.integrations.salesforce.get_salesforce_client") as mock_get_client:
        mock_sf = MagicMock()
        mock_sf.Account.get.return_value = {
            "Id": "001xx",
            "Name": "Acme Corp",
            "attributes": {"type": "Account", "url": "/services/data/v59.0/..."},
            "Industry": "Technology",
        }
        mock_get_client.return_value = mock_sf
        result = registry.call("salesforce.get_account", account_id="001xx")
        assert result["Name"] == "Acme Corp"


def test_salesforce_update_account_input_rejects_empty_fields_dict() -> None:
    """`fields` must be non-empty (Field(min_length=1)) — a write call
    with nothing to write is a malformed call, not a harmless no-op."""
    with patch("app.integrations.salesforce.get_salesforce_client"):
        with pytest.raises(ToolContractError):
            registry.call("salesforce.update_account", account_id="001xx", fields={})
