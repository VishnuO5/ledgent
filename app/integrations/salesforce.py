"""
Real Salesforce OAuth2 integration, authenticated against the Connected App
configured in Setup > App Manager on a Salesforce Developer Edition org.

Prefers the JWT Bearer flow (certificate-based, no password ever stored or
transmitted) — this is what a production system should use, per ADR-0006.
Falls back to the username-password flow ONLY when no private key is
configured, so a fresh clone still works for local dev before someone has
set up a Connected App certificate. The fallback logs a visible warning
every time it's used so it's never silently relied on in a real deployment.
"""

from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path
from typing import Any

from simple_salesforce import Salesforce, SalesforceAuthenticationFailed

from app.config import settings

logger = logging.getLogger(__name__)


class SalesforceClientError(RuntimeError):
    """Raised when the Salesforce client cannot authenticate or a call fails."""


def _load_private_key() -> str | None:
    """Returns PEM key contents from either SF_PRIVATE_KEY (inline) or
    SF_PRIVATE_KEY_FILE (path — e.g. a Secret Manager-mounted file in
    production). Inline value wins if both are set."""
    if settings.sf_private_key:
        return settings.sf_private_key
    if settings.sf_private_key_file:
        return Path(settings.sf_private_key_file).read_text(encoding="utf-8")
    return None


@lru_cache(maxsize=1)
def get_salesforce_client() -> Salesforce:
    """
    Returns a cached, authenticated Salesforce client. Cached because
    re-authenticating on every request is wasteful — simple_salesforce
    reuses the underlying session once connected.

    Auth method is chosen automatically: JWT Bearer if a private key is
    configured (preferred, production path), password flow otherwise
    (local-dev fallback only — see module docstring).
    """
    private_key = _load_private_key()

    try:
        if private_key:
            return Salesforce(
                username=settings.sf_username,
                consumer_key=settings.sf_client_id,
                privatekey=private_key,
                domain=settings.sf_domain,
            )

        logger.warning(
            "Salesforce JWT Bearer flow not configured (SF_PRIVATE_KEY / "
            "SF_PRIVATE_KEY_FILE unset) — falling back to username-password "
            "OAuth. This is a local-dev-only fallback; configure a "
            "Connected App certificate before deploying (see ADR-0006)."
        )
        return Salesforce(
            username=settings.sf_username,
            password=settings.sf_password,
            security_token=settings.sf_security_token,
            client_id=settings.sf_client_id,
            domain=settings.sf_domain,
        )
    except SalesforceAuthenticationFailed as exc:
        logger.error("Salesforce authentication failed: %s", exc)
        raise SalesforceClientError(f"Salesforce auth failed: {exc}") from exc


def get_account(account_id: str) -> dict[str, Any]:
    """Read-only lookup. Reads and writes are kept as separate functions so
    the Phase 4 policy gate can require approval on writes specifically."""
    sf = get_salesforce_client()
    try:
        return sf.Account.get(account_id)  # type: ignore[operator]  # simple-salesforce stubs mistype dynamic SObject attrs
    except Exception as exc:  # simple_salesforce raises varied exception types per call
        logger.error("Failed to fetch Account %s: %s", account_id, exc)
        raise SalesforceClientError(str(exc)) from exc


def get_case(case_id: str) -> dict[str, Any]:
    sf = get_salesforce_client()
    try:
        return sf.Case.get(case_id)  # type: ignore[operator]  # same stub gap as get_account
    except Exception as exc:
        logger.error("Failed to fetch Case %s: %s", case_id, exc)
        raise SalesforceClientError(str(exc)) from exc


def update_account(account_id: str, fields: dict[str, Any]) -> None:
    """Writes to Salesforce. This is the kind of call that will require
    policy evaluation + approval once Phase 4 is built."""
    sf = get_salesforce_client()
    try:
        sf.Account.update(account_id, fields)  # type: ignore[operator]  # same stub gap as get_account
    except Exception as exc:
        logger.error("Failed to update Account %s: %s", account_id, exc)
        raise SalesforceClientError(str(exc)) from exc
