from app.ledger.effect_keys import build_effect_key, hash_payload
from app.ledger.evidence import evidence_store
from app.ledger.store import EffectStatus, ledger_store


def test_effect_key_for_refund_is_semantic_not_random() -> None:
    key_a = build_effect_key(
        "billing.issue_refund", {"subscription_id": "sub_1001", "amount_cents": 4999, "reason": "x"}
    )
    key_b = build_effect_key(
        "billing.issue_refund", {"subscription_id": "sub_1001", "amount_cents": 4999, "reason": "y"}
    )
    assert key_a == key_b == "refund:sub_1001:4999"


def test_effect_key_differs_for_different_amounts() -> None:
    key_a = build_effect_key(
        "billing.issue_refund", {"subscription_id": "sub_1001", "amount_cents": 4999}
    )
    key_b = build_effect_key(
        "billing.issue_refund", {"subscription_id": "sub_1001", "amount_cents": 9999}
    )
    assert key_a != key_b


def test_generic_fallback_key_is_deterministic() -> None:
    args = {"account_id": "acc_1", "fields": {"Name": "New Name"}}
    assert build_effect_key("salesforce.update_account", args) == build_effect_key(
        "salesforce.update_account", args
    )


def test_hash_payload_is_stable_regardless_of_key_order() -> None:
    assert hash_payload({"a": 1, "b": 2}) == hash_payload({"b": 2, "a": 1})


def test_record_intent_then_mark_settled_round_trips() -> None:
    effect_key = "refund:sub_test_1:1000"
    ledger_store.record_intent(
        action_id="action-1",
        effect_key=effect_key,
        tool_name="billing.issue_refund",
        request_payload={"subscription_id": "sub_test_1", "amount_cents": 1000},
    )
    row = ledger_store.get_latest(effect_key)
    assert row is not None
    assert row["status"] == EffectStatus.PENDING.value
    assert row["attempt"] == 1

    ledger_store.mark_settled(
        action_id="action-1", effect_key=effect_key, response_payload={"refund_id": "rf_1"}
    )
    row = ledger_store.get_latest(effect_key)
    assert row["status"] == EffectStatus.SETTLED.value
    assert row["response"] == {"refund_id": "rf_1"}
    assert row["response_hash"] is not None


def test_mark_unknown_appears_in_list_unresolved() -> None:
    effect_key = "refund:sub_test_2:2000"
    ledger_store.record_intent(
        action_id="action-2",
        effect_key=effect_key,
        tool_name="billing.issue_refund",
        request_payload={"subscription_id": "sub_test_2", "amount_cents": 2000},
    )
    ledger_store.mark_unknown(action_id="action-2", effect_key=effect_key, error="timeout")

    unresolved = ledger_store.list_unresolved()
    assert any(r["effect_key"] == effect_key and r["status"] == "UNKNOWN" for r in unresolved)


def test_second_attempt_increments_attempt_counter() -> None:
    effect_key = "refund:sub_test_3:3000"
    ledger_store.record_intent(
        action_id="action-3",
        effect_key=effect_key,
        tool_name="billing.issue_refund",
        request_payload={"subscription_id": "sub_test_3", "amount_cents": 3000},
    )
    ledger_store.record_intent(
        action_id="action-3",
        effect_key=effect_key,
        tool_name="billing.issue_refund",
        request_payload={"subscription_id": "sub_test_3", "amount_cents": 3000},
    )
    row = ledger_store.get_latest(effect_key)
    assert row["attempt"] == 2


def test_a_new_incident_after_resolution_does_not_inherit_old_attempt_count() -> None:
    """Regression test for a real bug caught by tests/test_seed_script.py's
    determinism test at scale: a long-resolved effect for the same
    effect_key must NOT inflate the attempt counter of a brand-new,
    unrelated incident for that same key (e.g. the same subscription
    refunded the identical amount on two separate occasions)."""
    effect_key = "refund:sub_test_reuse:5000"

    # First incident: two attempts, then a clean resolution.
    ledger_store.record_intent(
        action_id="action-old-1",
        effect_key=effect_key,
        tool_name="billing.issue_refund",
        request_payload={"subscription_id": "sub_test_reuse", "amount_cents": 5000},
    )
    ledger_store.record_intent(
        action_id="action-old-1",
        effect_key=effect_key,
        tool_name="billing.issue_refund",
        request_payload={"subscription_id": "sub_test_reuse", "amount_cents": 5000},
    )
    ledger_store.mark_settled(
        action_id="action-old-1", effect_key=effect_key, response_payload={"refund_id": "rf_old"}
    )
    assert ledger_store.get_latest(effect_key)["attempt"] == 2

    # A brand new, unrelated incident for the identical effect_key must
    # start back at attempt 1, not 3.
    ledger_store.record_intent(
        action_id="action-new-1",
        effect_key=effect_key,
        tool_name="billing.issue_refund",
        request_payload={"subscription_id": "sub_test_reuse", "amount_cents": 5000},
    )
    row = ledger_store.get_latest(effect_key)
    assert row["attempt"] == 1
    assert row["action_id"] == "action-new-1"


def test_evidence_bundle_records_and_retrieves() -> None:
    evidence_store.record(
        action_id="action-evidence-1",
        tool_name="billing.issue_refund",
        policy_decision="risk_level=HIGH requires approval",
        before_state={"status": "CANCELLED"},
        after_state={"refund_id": "rf_9"},
        request_payload={"subscription_id": "sub_1001", "amount_cents": 4999},
        response_payload={"refund_id": "rf_9"},
    )
    bundles = evidence_store.get_for_action("action-evidence-1")
    assert len(bundles) == 1
    bundle = bundles[0]
    assert bundle["before_state"] == {"status": "CANCELLED"}
    assert bundle["after_state"] == {"refund_id": "rf_9"}
    assert bundle["request_hash"] is not None
    assert bundle["response_hash"] is not None
