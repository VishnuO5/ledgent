"""
Phase 7 — concurrency test for the Saga-pattern compensator
(app/agent/reconciler.py), matching the same pattern
tests/test_concurrency.py already established for execute_action() and
resolve_approval() (ADR-0016): fire multiple threads at the same action
id and prove exactly one of them actually drives the resolution, the
rest fail cleanly with ReconciliationError rather than double-compensating.

This was a real, previously-untested gap: reconciler.py acquires
`action_store.lock_for(action_id)` the same way orchestrator.py does,
but that guarantee had never actually been exercised under concurrency
for reconcile() specifically before this test.
"""

from __future__ import annotations

import threading
from unittest.mock import patch

from app.agent.orchestrator import execute_action
from app.agent.reconciler import ReconciliationError, reconcile
from app.agent.state import AgentState
from app.integrations.billing_client import BillingTimeoutError
from app.ledger.store import EffectStatus, ledger_store
from tests.test_reconciliation import _approved_refund_action


def test_concurrent_reconcile_calls_only_one_succeeds() -> None:
    action = _approved_refund_action("sub_recon_concurrency_1")
    with patch(
        "app.integrations.billing_client.issue_refund",
        side_effect=BillingTimeoutError("timed out"),
    ):
        execute_action(action)
    assert action.state == AgentState.RECONCILIATION_NEEDED

    results: list[AgentState | None] = []
    errors: list[Exception] = []
    lock = threading.Lock()

    def _worker() -> None:
        try:
            with patch(
                "app.integrations.billing_client.list_refunds",
                return_value=[
                    {
                        "refund_id": "rf_concurrent",
                        "subscription_id": "sub_recon_concurrency_1",
                        "amount_cents": 4999,
                    }
                ],
            ):
                resolved = reconcile(action.id)
            with lock:
                results.append(resolved.state)
        except ReconciliationError as exc:
            with lock:
                errors.append(exc)

    threads = [threading.Thread(target=_worker) for _ in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    # Exactly one thread got to actually run reconcile()'s full body;
    # the other nine hit the `state != RECONCILIATION_NEEDED` guard
    # (either because the winner already moved it to RECONCILING/
    # SUCCEEDED, or because they lost the race for the lock after the
    # state had already changed) and raised ReconciliationError cleanly
    # instead of double-compensating.
    assert len(results) == 1
    assert results[0] == AgentState.SUCCEEDED
    assert len(errors) == 9

    row = ledger_store.get_latest("refund:sub_recon_concurrency_1:4999")
    assert row["status"] == EffectStatus.RECONCILED.value


def test_reconcile_all_sweeps_every_unresolved_action() -> None:
    actions = []
    for i in range(3):
        action = _approved_refund_action(f"sub_recon_sweep_{i}", amount_cents=1000 + i)
        with patch(
            "app.integrations.billing_client.issue_refund",
            side_effect=BillingTimeoutError("timed out"),
        ):
            execute_action(action)
        assert action.state == AgentState.RECONCILIATION_NEEDED
        actions.append(action)

    from app.agent.reconciler import reconcile_all

    with (
        patch("app.integrations.billing_client.list_refunds", return_value=[]),
        patch(
            "app.integrations.billing_client.issue_refund",
            return_value={
                "refund_id": "rf_swept",
                "subscription_id": "sub_recon_sweep",
                "amount_cents": 1000,
                "status": "COMPLETED",
                "created_at": "2026-01-01T00:00:00+00:00",
            },
        ),
    ):
        resolved = reconcile_all()

    assert len(resolved) == 3
    assert all(a.state == AgentState.SUCCEEDED for a in resolved)
