from __future__ import annotations

from unittest.mock import patch

from fastapi.testclient import TestClient

from app.agent.state import AgentState
from app.audit.store import audit_store
from app.main import app
from app.mcp.registry import registry
from app.policy.types import Role

client = TestClient(app)


def test_record_event_and_get_timeline_round_trips() -> None:
    audit_store.record_event(
        action_id="a1",
        case_id="case-1",
        from_state=None,
        to_state=AgentState.CREATED,
        detail="created",
        actor_role=None,
    )
    audit_store.record_event(
        action_id="a1",
        case_id="case-1",
        from_state=AgentState.CREATED,
        to_state=AgentState.CONTEXT_GATHERING,
        detail="fetching context",
        actor_role=Role.AGENT.value,
    )

    timeline = audit_store.get_timeline("a1")
    assert [e["to_state"] for e in timeline] == ["CREATED", "CONTEXT_GATHERING"]
    assert timeline[0]["from_state"] is None
    assert timeline[1]["actor_role"] == "agent"
    # Ordering is stable and monotonic (asserted via the auto-increment id).
    assert timeline[0]["id"] < timeline[1]["id"]


def test_action_snapshot_persist_and_load_round_trips() -> None:
    from app.agent.models import AgentAction

    action = AgentAction(id="snap-1", case_id="case-snap")
    action.state = AgentState.REASONING
    audit_store.persist_action_snapshot(action)

    loaded = audit_store.load_action_snapshot("snap-1")
    assert loaded is not None
    assert loaded.id == "snap-1"
    assert loaded.state == AgentState.REASONING

    # Upsert: persisting again with a new state updates the same row.
    action.state = AgentState.SUCCEEDED
    audit_store.persist_action_snapshot(action)
    reloaded = audit_store.load_action_snapshot("snap-1")
    assert reloaded is not None
    assert reloaded.state == AgentState.SUCCEEDED


def test_load_action_snapshot_missing_returns_none() -> None:
    assert audit_store.load_action_snapshot("does-not-exist") is None


def test_full_case_run_produces_complete_reconstructable_timeline() -> None:
    """End-to-end: running one case through the real synchronous path
    writes a complete, correctly-ordered audit trail that the API's
    GET /v1/audit/{id} endpoint returns."""
    with patch.object(registry, "call") as mock_call:
        mock_call.return_value = {
            "id": "sub_audit_1",
            "status": "CANCELLED",
            "amount_cents": 999,
        }
        response = client.post(
            "/v1/agent/cases/sync",
            json={
                "case_id": "audit-case-1",
                "subscription_id": "sub_audit_1",
                "caller_role": "agent",
            },
        )
    action_id = response.json()["id"]
    assert response.json()["state"] == "APPROVAL_REQUIRED"

    timeline_response = client.get(f"/v1/audit/{action_id}")
    assert timeline_response.status_code == 200
    events = timeline_response.json()["events"]
    to_states = [e["to_state"] for e in events]
    assert to_states == [
        "CONTEXT_GATHERING",
        "REASONING",
        "ACTION_PROPOSED",
        "POLICY_CHECK",
        "APPROVAL_REQUIRED",
    ]
    # The policy decision is classified as its own event_type, distinct
    # from a plain state transition -- this is what makes the timeline
    # actually answer "why" and not just "what changed".
    assert events[-1]["event_type"] == "POLICY_DECISION"


def test_audit_timeline_404_for_unknown_action() -> None:
    response = client.get("/v1/audit/does-not-exist-at-all")
    assert response.status_code == 404
