"""
Phase 7: real input/output JSON Schemas for every MCP tool.

The project plan's Phase 2 section says tool metadata carries
`input_schema` / `output_schema` alongside `risk_level` etc., and that
this metadata "is not decorative." Phases 0-6 built four real tools but
never actually attached those two fields — `ToolMetadata` only ever
carried risk/scope/PII/reversibility. That's a real gap between the plan
and the code, not a rewrite of either: this module closes it by defining
one Pydantic model per tool input and output, and `app/mcp/types.py` /
`app/mcp/tools.py` now attach the resulting JSON Schemas to every
registered tool. `app/mcp/registry.py` enforces them on every call (see
ADR-0017), and `tests/test_mcp_contracts.py` is the contract-test tier
the plan's Phase 7 section calls for.

Each *Input model documents exactly the kwargs a caller must pass to
`registry.call(name, **kwargs)`. Each *Output model documents exactly the
shape callers (the orchestrator, the policy layer, a future dashboard)
can rely on getting back — this is deliberately a strict subset of what
the real Salesforce/billing APIs return, not a mirror of every field,
so the contract stays honest about what THIS project promises versus
what the underlying system happens to also send.

Phase 1 (ADR-0021) adds notification.send_receipt's schemas at the
bottom, following the exact same pattern as the billing tools above it.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, EmailStr, Field


# ---------------------------------------------------------------------
# salesforce.get_account
# ---------------------------------------------------------------------
class SalesforceGetAccountInput(BaseModel):
    account_id: str = Field(min_length=1)


class SalesforceGetAccountOutput(BaseModel):
    """Salesforce's REST API returns far more than these two fields (an
    `attributes` block, every custom field on the org, etc.) — this
    contract only commits to the subset this project actually reads
    downstream. Extra fields are allowed through (`extra="allow"`)
    rather than stripped or rejected, since rejecting a real Salesforce
    response for having *more* fields than promised would be the wrong
    kind of strictness."""

    model_config = {"extra": "allow"}

    Id: str
    Name: str


# ---------------------------------------------------------------------
# salesforce.update_account
# ---------------------------------------------------------------------
class SalesforceUpdateAccountInput(BaseModel):
    account_id: str = Field(min_length=1)
    fields: dict[str, Any] = Field(min_length=1)


class SalesforceUpdateAccountOutput(BaseModel):
    account_id: str
    updated_fields: list[str]


# ---------------------------------------------------------------------
# billing.get_subscription
# ---------------------------------------------------------------------
class BillingGetSubscriptionInput(BaseModel):
    subscription_id: str = Field(min_length=1)


class BillingGetSubscriptionOutput(BaseModel):
    id: str
    customer_id: str
    status: str
    amount_cents: int = Field(ge=0)
    updated_at: str


# ---------------------------------------------------------------------
# billing.issue_refund
# ---------------------------------------------------------------------
class BillingIssueRefundInput(BaseModel):
    subscription_id: str = Field(min_length=1)
    amount_cents: int = Field(gt=0)
    reason: str = Field(min_length=1)


class BillingIssueRefundOutput(BaseModel):
    refund_id: str
    subscription_id: str
    amount_cents: int = Field(gt=0)
    status: str
    created_at: str


# ---------------------------------------------------------------------
# billing.list_refunds (Phase 3/6 addition — the reconciliation
# compensator's "re-check billing state first" read, see
# app/agent/reconciler.py and ADR-0021)
class BillingListRefundsInput(BaseModel):
    subscription_id: str = Field(min_length=1)


class BillingListRefundsOutput(BaseModel):
    model_config = {"extra": "allow"}

    refunds: list[dict[str, Any]]


# notification.send_receipt (Phase 1 / ADR-0021 — second downstream
# system: notification_service/)
# ---------------------------------------------------------------------
class NotificationSendReceiptInput(BaseModel):
    subscription_id: str = Field(min_length=1)
    customer_email: EmailStr
    customer_name: str = Field(min_length=1)
    amount_cents: int = Field(gt=0)
    reason: str = Field(min_length=1)


class NotificationSendReceiptOutput(BaseModel):
    notification_id: str
    subscription_id: str
    channel: str
    status: str
    sent_at: str


def json_schema(model: type[BaseModel]) -> dict[str, Any]:
    """Thin wrapper so tools.py reads as declarative registration rather
    than repeating `.model_json_schema()` everywhere."""
    return model.model_json_schema()
