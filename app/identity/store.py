"""
IdentityStore — the credential lifecycle layer for non-human (agent)
identities (ADR-0022). The one place that issues, verifies, and revokes
per-agent tokens; everything else (a future identity-bound MCP call,
a future /admin/identities endpoint) reads through this module rather
than touching app.identity.models directly, matching the same
single-owner-per-table discipline as app/audit/store.py and
app/ledger/store.py.

Scope note: this batch ships the credential lifecycle itself --
issue/verify/revoke/inventory/staleness-detection -- fully working and
tested. Binding individual MCP tool calls to a specific agent identity
(so a compromised agent's calls are constrained to its declared scope)
is Phase 2's identity-bound-calls work, which depends on this module
existing first and is intentionally not included here -- see the
project's phase dependency chain (Phase 5 is a root; Phase 2b consumes
it next).
"""

from __future__ import annotations

import json as _json
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select

from app.audit.db import get_session
from app.identity.models import AgentIdentityRecord
from app.identity.tokens import (
    IdentityClaims,
    InvalidTokenError,
    decode_and_verify_signature,
    issue_token,
)


class IdentityError(RuntimeError):
    pass


class IdentityStore:
    def issue(self, agent_name: str, scope: list[str], ttl_seconds: int) -> str:
        """Issues a fresh credential for `agent_name`, overwriting any
        existing one. This IS the "nothing lives longer than its stated
        TTL" enforcement point -- there is exactly one active
        (token_id, expires_at) per agent, stored server-side, so a
        previously-issued token stops verifying the moment a new one is
        issued, independent of whether its own unexpired signature would
        otherwise still check out."""
        token, claims = issue_token(agent_name, scope, ttl_seconds)
        now = datetime.now(UTC)
        with get_session() as session:
            existing = session.get(AgentIdentityRecord, agent_name)
            if existing is None:
                session.add(
                    AgentIdentityRecord(
                        agent_name=agent_name,
                        token_id=claims.token_id,
                        scope_json=_json.dumps(claims.scope),
                        issued_at=now,
                        expires_at=now + timedelta(seconds=ttl_seconds),
                        ttl_seconds=ttl_seconds,
                        revoked=False,
                    )
                )
            else:
                existing.token_id = claims.token_id
                existing.scope_json = _json.dumps(claims.scope)
                existing.issued_at = now
                existing.expires_at = now + timedelta(seconds=ttl_seconds)
                existing.ttl_seconds = ttl_seconds
                existing.revoked = False
                existing.last_used_at = None
        return token

    def verify(self, token: str, required_scope: str | None = None) -> IdentityClaims:
        """Full verification: signature + expiry claim (via
        decode_and_verify_signature), THEN the server-side checks a
        signature alone can never provide -- is this still the agent's
        current credential (token_id match), has it been explicitly
        revoked, and does the DB's own expiry (not just the token's
        embedded claim) still hold. On success, stamps last_used_at,
        which is what backs the "last-used" column an NHI inventory view
        needs to flag a credential that's valid but has gone quiet."""
        claims = decode_and_verify_signature(token)  # raises InvalidTokenError

        with get_session() as session:
            row = session.get(AgentIdentityRecord, claims.agent_name)
            if row is None:
                raise InvalidTokenError(f"Unknown agent identity: {claims.agent_name}")
            if row.revoked:
                raise InvalidTokenError(f"Credential for '{claims.agent_name}' has been revoked")
            if row.token_id != claims.token_id:
                raise InvalidTokenError(
                    f"Token for '{claims.agent_name}' has been superseded by a newer credential"
                )
            now = datetime.now(UTC)
            row_expires_at = row.expires_at
            if row_expires_at.tzinfo is None:
                row_expires_at = row_expires_at.replace(tzinfo=UTC)
            if now >= row_expires_at:
                raise InvalidTokenError(f"Credential for '{claims.agent_name}' has expired")
            if required_scope is not None and required_scope not in claims.scope:
                raise IdentityError(
                    f"Agent '{claims.agent_name}' token does not grant scope '{required_scope}'"
                )
            row.last_used_at = now

        return claims

    def revoke(self, agent_name: str) -> None:
        with get_session() as session:
            row = session.get(AgentIdentityRecord, agent_name)
            if row is None:
                raise IdentityError(f"Unknown agent identity: {agent_name}")
            row.revoked = True

    def list_identities(self, stale_after_days: int = 30) -> list[dict[str, Any]]:
        """The NHI inventory view: every live credential, its scope, its
        age, and whether it's stale or overprivileged-by-inactivity.
        Feeds a future /admin/identities endpoint (Phase 9) without that
        endpoint needing to know anything about how staleness is
        computed."""
        now = datetime.now(UTC)
        with get_session() as session:
            rows = session.execute(select(AgentIdentityRecord)).scalars().all()
            result = []
            for row in rows:
                expires_at = (
                    row.expires_at if row.expires_at.tzinfo else row.expires_at.replace(tzinfo=UTC)
                )
                issued_at = (
                    row.issued_at if row.issued_at.tzinfo else row.issued_at.replace(tzinfo=UTC)
                )
                last_used = row.last_used_at
                if last_used is not None and last_used.tzinfo is None:
                    last_used = last_used.replace(tzinfo=UTC)
                is_expired = now >= expires_at
                age_days = (now - issued_at).days
                stale = (
                    last_used is None
                    and age_days >= stale_after_days
                    and not row.revoked
                    and not is_expired
                )
                result.append(
                    {
                        "agent_name": row.agent_name,
                        "scope": _json.loads(row.scope_json),
                        "issued_at": row.issued_at.isoformat(),
                        "expires_at": row.expires_at.isoformat(),
                        "ttl_seconds": row.ttl_seconds,
                        "last_used_at": row.last_used_at.isoformat() if row.last_used_at else None,
                        "revoked": row.revoked,
                        "expired": is_expired,
                        "stale": stale,
                    }
                )
            return result


identity_store = IdentityStore()
