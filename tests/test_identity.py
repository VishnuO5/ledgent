import pytest

from app.identity.store import IdentityError, identity_store
from app.identity.tokens import InvalidTokenError


def test_issue_then_verify_round_trips() -> None:
    token = identity_store.issue("refund-agent", scope=["billing:write"], ttl_seconds=3600)
    claims = identity_store.verify(token)
    assert claims.agent_name == "refund-agent"
    assert claims.scope == ["billing:write"]


def test_verify_stamps_last_used_at() -> None:
    token = identity_store.issue("entitlement-agent", scope=["billing:read"], ttl_seconds=3600)
    identity_store.verify(token)
    inventory = {row["agent_name"]: row for row in identity_store.list_identities()}
    assert inventory["entitlement-agent"]["last_used_at"] is not None


def test_expired_token_fails_verification() -> None:
    token = identity_store.issue("short-lived-agent", scope=["billing:read"], ttl_seconds=-1)
    with pytest.raises(InvalidTokenError):
        identity_store.verify(token)


def test_reissuing_invalidates_the_previous_token() -> None:
    """This is the concrete "nothing lives longer than its stated TTL"
    enforcement the plan calls for: a still-unexpired-by-its-own-claim
    token must stop working the moment a new one is issued for the same
    agent."""
    old_token = identity_store.issue(
        "case-update-agent", scope=["salesforce:write"], ttl_seconds=3600
    )
    identity_store.issue("case-update-agent", scope=["salesforce:write"], ttl_seconds=3600)

    with pytest.raises(InvalidTokenError, match="superseded"):
        identity_store.verify(old_token)


def test_revoked_credential_fails_verification() -> None:
    token = identity_store.issue("revocable-agent", scope=["billing:read"], ttl_seconds=3600)
    identity_store.revoke("revocable-agent")
    with pytest.raises(InvalidTokenError, match="revoked"):
        identity_store.verify(token)


def test_revoking_unknown_agent_raises() -> None:
    with pytest.raises(IdentityError):
        identity_store.revoke("does-not-exist-agent")


def test_required_scope_is_enforced() -> None:
    token = identity_store.issue("scoped-agent", scope=["billing:read"], ttl_seconds=3600)
    identity_store.verify(token, required_scope="billing:read")
    with pytest.raises(IdentityError):
        identity_store.verify(token, required_scope="billing:write")


def test_tampered_token_signature_is_rejected() -> None:
    token = identity_store.issue("tamper-test-agent", scope=["billing:read"], ttl_seconds=3600)
    payload_b64, signature = token.split(".", 1)
    tampered = f"{payload_b64}.{signature[:-1]}{'0' if signature[-1] != '0' else '1'}"
    with pytest.raises(InvalidTokenError, match="Signature"):
        identity_store.verify(tampered)


def test_list_identities_flags_stale_credential() -> None:
    identity_store.issue("stale-check-agent", scope=["billing:read"], ttl_seconds=3600)
    rows = identity_store.list_identities(stale_after_days=0)
    inventory = {row["agent_name"]: row for row in rows}
    # Never used, age >= 0 days, not revoked, not expired -> stale.
    assert inventory["stale-check-agent"]["stale"] is True


def test_list_identities_does_not_flag_recently_used_credential() -> None:
    token = identity_store.issue("active-agent", scope=["billing:read"], ttl_seconds=3600)
    identity_store.verify(token)
    rows = identity_store.list_identities(stale_after_days=0)
    inventory = {row["agent_name"]: row for row in rows}
    assert inventory["active-agent"]["stale"] is False
