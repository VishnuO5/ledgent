"""
Phase 6 — tests for the lightweight per-stage tracing
(app/ledger/tracing.py) wired into app/agent/orchestrator.py. Proves the
waterfall is actually populated by a real case run, not just that the
`span()` context manager itself works in isolation.
"""

from __future__ import annotations

from unittest.mock import patch

from app.agent.orchestrator import run_case
from app.ledger.tracing import span, trace_store
from app.mcp.registry import registry


def test_span_records_a_duration() -> None:
    with span("corr-1", "unit_test_stage"):
        pass
    waterfall = trace_store.get_waterfall("corr-1")
    assert len(waterfall) == 1
    assert waterfall[0]["stage"] == "unit_test_stage"
    assert waterfall[0]["duration_ms"] >= 0


def test_run_case_produces_a_multi_stage_waterfall() -> None:
    with patch.object(registry, "call") as mock_call:
        mock_call.return_value = {
            "id": "sub_1001",
            "customer_id": "cust_001",
            "status": "CANCELLED",
            "amount_cents": 4999,
        }
        action = run_case(case_id="trace-case-1", subscription_id="sub_1001")

    waterfall = trace_store.get_waterfall(action.id)
    stages = [row["stage"] for row in waterfall]
    assert "context_gathering" in stages
    assert "reasoning" in stages
    assert "proposal_and_policy_and_execution" in stages
    # billing.issue_refund is HIGH risk -> APPROVAL_REQUIRED, so no
    # tool_call span is expected on this path (nothing executed yet).
    assert all(row["duration_ms"] >= 0 for row in waterfall)


def test_run_case_active_subscription_only_traces_two_stages() -> None:
    with patch.object(registry, "call") as mock_call:
        mock_call.return_value = {
            "id": "sub_1001",
            "customer_id": "cust_001",
            "status": "ACTIVE",
            "amount_cents": 4999,
        }
        action = run_case(case_id="trace-case-2", subscription_id="sub_1001")

    waterfall = trace_store.get_waterfall(action.id)
    stages = [row["stage"] for row in waterfall]
    assert stages == ["context_gathering", "reasoning"]
