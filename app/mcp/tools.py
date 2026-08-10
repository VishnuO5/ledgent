"""
Concrete MCP tool definitions. Each tool wraps one Salesforce, billing, or
notification operation and carries the metadata the Phase 4 policy gate
depends on.

Importing this module registers all tools into the shared registry as a
side effect — the agent orchestrator imports this module for exactly that
reason (see app/agent/orchestrator.py).

Phase 1 (ADR-0021) adds notification.send_receipt — the second downstream
system beyond Salesforce/billing, following the exact same
metadata/handler/registration shape as the tools already here.
"""

from __future__ import annotations

from typing import Any

from app.integrations import billing_client, notification_client, salesforce
from app.mcp.registry import registry
from app.mcp.schemas import (
    BillingGetSubscriptionInput,
    BillingGetSubscriptionOutput,
    BillingIssueRefundInput,
    BillingIssueRefundOutput,
    BillingListRefundsInput,
    BillingListRefundsOutput,
    NotificationSendReceiptInput,
    NotificationSendReceiptOutput,
    SalesforceGetAccountInput,
    SalesforceGetAccountOutput,
    SalesforceUpdateAccountInput,
    SalesforceUpdateAccountOutput,
    json_schema,
)
from app.mcp.types import PIIClassification, ReadWrite, RiskLevel, ToolMetadata


def _salesforce_get_account(account_id: str) -> dict[str, Any]:
    return salesforce.get_account(account_id)


def _salesforce_update_account(account_id: str, fields: dict[str, Any]) -> dict[str, Any]:
    salesforce.update_account(account_id, fields)
    return {"account_id": account_id, "updated_fields": list(fields.keys())}


def _billing_get_subscription(subscription_id: str) -> dict[str, Any]:
    return billing_client.get_subscription(subscription_id)


def _billing_issue_refund(subscription_id: str, amount_cents: int, reason: str) -> dict[str, Any]:
    return billing_client.issue_refund(subscription_id, amount_cents, reason)


def _billing_list_refunds(subscription_id: str) -> dict[str, Any]:
    return {"refunds": billing_client.list_refunds(subscription_id)}


def _notification_send_receipt(
    subscription_id: str,
    customer_email: str,
    customer_name: str,
    amount_cents: int,
    reason: str,
) -> dict[str, Any]:
    return notification_client.send_receipt(
        subscription_id=subscription_id,
        customer_email=customer_email,
        customer_name=customer_name,
        amount_cents=amount_cents,
        reason=reason,
    )


def register_all_tools() -> None:
    registry.register(
        ToolMetadata(
            name="salesforce.get_account",
            description="Read a Salesforce Account by ID.",
            risk_level=RiskLevel.LOW,
            read_or_write=ReadWrite.READ,
            required_scope="salesforce:read",
            pii_classification=PIIClassification.CONTAINS_PII,
            reversible=True,
            input_schema=json_schema(SalesforceGetAccountInput),
            output_schema=json_schema(SalesforceGetAccountOutput),
        ),
        _salesforce_get_account,
    )

    registry.register(
        ToolMetadata(
            name="salesforce.update_account",
            description="Update fields on a Salesforce Account.",
            risk_level=RiskLevel.HIGH,
            read_or_write=ReadWrite.WRITE,
            required_scope="salesforce:write",
            pii_classification=PIIClassification.CONTAINS_PII,
            reversible=False,
            input_schema=json_schema(SalesforceUpdateAccountInput),
            output_schema=json_schema(SalesforceUpdateAccountOutput),
        ),
        _salesforce_update_account,
    )

    registry.register(
        ToolMetadata(
            name="billing.get_subscription",
            description="Read subscription status and amount from the billing service.",
            risk_level=RiskLevel.LOW,
            read_or_write=ReadWrite.READ,
            required_scope="billing:read",
            pii_classification=PIIClassification.NONE,
            reversible=True,
            input_schema=json_schema(BillingGetSubscriptionInput),
            output_schema=json_schema(BillingGetSubscriptionOutput),
        ),
        _billing_get_subscription,
    )

    registry.register(
        ToolMetadata(
            name="billing.issue_refund",
            description="Issue a refund against a subscription in the billing service.",
            risk_level=RiskLevel.HIGH,
            read_or_write=ReadWrite.WRITE,
            required_scope="billing:write",
            pii_classification=PIIClassification.NONE,
            reversible=False,
            input_schema=json_schema(BillingIssueRefundInput),
            output_schema=json_schema(BillingIssueRefundOutput),
        ),
        _billing_issue_refund,
    )

    registry.register(
        ToolMetadata(
            name="billing.list_refunds",
            description=(
                "Read the billing service's own record of refunds for a subscription. "
                "Used by the Phase 3/6 reconciliation compensator to re-check the true "
                "downstream state after an ambiguous (timed-out) refund attempt, rather "
                "than trusting only a possibly-lost response. See ADR-0021."
            ),
            risk_level=RiskLevel.LOW,
            read_or_write=ReadWrite.READ,
            required_scope="billing:read",
            pii_classification=PIIClassification.NONE,
            reversible=True,
            input_schema=json_schema(BillingListRefundsInput),
            output_schema=json_schema(BillingListRefundsOutput),
        ),
        _billing_list_refunds,
    )

    # Phase 1 / ADR-0021: the second downstream system. Deliberately
    # LOW risk + reversible=False-is-fine-here because sending a receipt
    # email has no undo semantics but also carries no business-state risk
    # the way a refund or account write does — it's the same
    # risk/reversibility judgment call billing.get_subscription already
    # models for reads, applied to a write that just fires a
    # side-communication rather than mutating a system of record.
    registry.register(
        ToolMetadata(
            name="notification.send_receipt",
            description="Send a refund receipt notification for a subscription.",
            risk_level=RiskLevel.LOW,
            read_or_write=ReadWrite.WRITE,
            required_scope="notification:write",
            pii_classification=PIIClassification.CONTAINS_PII,
            reversible=False,
            input_schema=json_schema(NotificationSendReceiptInput),
            output_schema=json_schema(NotificationSendReceiptOutput),
        ),
        _notification_send_receipt,
    )


register_all_tools()
