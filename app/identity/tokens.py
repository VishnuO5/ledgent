"""
Signed, short-lived agent identity tokens (ADR-0022).

Deliberately modeled on the same primitive the project already trusts
for approval callbacks (app/security/hmac_verify.py: HMAC-SHA256,
constant-time comparison) rather than reaching for a JWT library and a
second cryptographic dependency for what is, at this project's scale, the
same shape of problem: prove a caller holds a secret, over an
otherwise-unauthenticated channel.

This is NOT a claim to have built SPIFFE/SPIRE (real workload-identity
attestation via mTLS-issued short-lived certificates). It is a scoped,
honestly-labelled stand-in for the one property this project can
actually demonstrate without a certificate authority: a per-agent,
short-lived, scope-bound, revocable credential, issued and tracked
through an explicit lifecycle instead of a static, indefinitely-lived
secret. Say that explicitly in an interview rather than overclaiming
"SPIFFE" -- see ADR-0022.

Token shape: base64url(json_payload) + "." + hex_hmac_signature(payload).
`identity_token_secret` is a distinct config value from `hmac_secret`
(ADR-0010) on purpose -- domain-separating the two prevents a signature
valid for one purpose (approval callbacks) from also being valid for the
other (agent identity) if either secret were ever reused or confused.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
import uuid
from dataclasses import dataclass
from typing import Any

from app.config import settings


class InvalidTokenError(RuntimeError):
    pass


@dataclass(frozen=True)
class IdentityClaims:
    agent_name: str
    scope: list[str]
    token_id: str
    issued_at: int
    expires_at: int


def _sign(payload_b64: bytes) -> str:
    key = settings.identity_token_secret.encode()
    return hmac.new(key, payload_b64, hashlib.sha256).hexdigest()


def issue_token(agent_name: str, scope: list[str], ttl_seconds: int) -> tuple[str, IdentityClaims]:
    now = int(time.time())
    claims = IdentityClaims(
        agent_name=agent_name,
        scope=sorted(scope),
        token_id=uuid.uuid4().hex,
        issued_at=now,
        expires_at=now + ttl_seconds,
    )
    payload: dict[str, Any] = {
        "agent": claims.agent_name,
        "scope": claims.scope,
        "jti": claims.token_id,
        "iat": claims.issued_at,
        "exp": claims.expires_at,
    }
    payload_b64 = base64.urlsafe_b64encode(json.dumps(payload, sort_keys=True).encode())
    signature = _sign(payload_b64)
    token = f"{payload_b64.decode()}.{signature}"
    return token, claims


def decode_and_verify_signature(token: str) -> IdentityClaims:
    """Verifies the token's own signature and expiry claim. Does NOT
    check revocation or whether this is still the agent's *current*
    credential -- that requires the database and belongs to
    app.identity.store.IdentityStore.verify(), which calls this first
    and then checks the DB row's token_id and revoked flag."""
    try:
        payload_b64, signature = token.split(".", 1)
    except ValueError as exc:
        raise InvalidTokenError("Malformed token") from exc

    expected_signature = _sign(payload_b64.encode())
    if not hmac.compare_digest(expected_signature, signature):
        raise InvalidTokenError("Signature verification failed")

    try:
        payload = json.loads(base64.urlsafe_b64decode(payload_b64.encode()))
    except (ValueError, UnicodeDecodeError) as exc:
        raise InvalidTokenError("Malformed token payload") from exc

    claims = IdentityClaims(
        agent_name=payload["agent"],
        scope=payload["scope"],
        token_id=payload["jti"],
        issued_at=payload["iat"],
        expires_at=payload["exp"],
    )

    if int(time.time()) >= claims.expires_at:
        raise InvalidTokenError(f"Token for '{claims.agent_name}' has expired")

    return claims
