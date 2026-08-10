"""
A real Salesforce integration test — genuinely live, not mocked — guarded
by a skip when no Developer Edition credentials are configured. This is
the SAME honest "not_configured, not broken" pattern GET /ready already
uses in app/main.py. Every other test in this project deliberately mocks
Salesforce (see tests/test_salesforce.py's own docstring: "no live
Salesforce calls in the test suite ... important for CI, where
Salesforce secrets shouldn't be exposed anyway") — this file is the one
place that intentionally breaks that rule, opt-in only, for someone
running the suite locally with real org credentials in `.env`.
"""

from __future__ import annotations

import pytest

from app.config import settings

pytestmark = __import__("pytest").mark.integration

_has_real_credentials = bool(
    settings.sf_username and settings.sf_password and settings.sf_client_id
)


@pytest.mark.skipif(
    not _has_real_credentials,
    reason=(
        "No Salesforce Developer Edition credentials configured (sf_username/"
        "sf_password/sf_client_id in .env) -- this test is opt-in only, "
        "exactly like GET /ready reporting 'not_configured' rather than "
        "failing. Set up a free Developer Edition org + Connected App to "
        "run this test for real; see README.md's Phase 1 section."
    ),
)
def test_get_account_against_real_salesforce_org() -> None:
    from app.integrations.salesforce import get_account, get_salesforce_client

    # Forces a real OAuth2 login against the configured org before the
    # actual call, so an auth failure is reported clearly as this test
    # failing rather than an opaque downstream error.
    get_salesforce_client()

    # NOTE: replace with a real Account Id that exists in your org, or
    # set SF_TEST_ACCOUNT_ID in .env and read it here — left as a
    # documented manual step rather than guessing an id that doesn't
    # exist in every reader's org.
    account_id = settings.model_extra.get("sf_test_account_id") if settings.model_extra else None
    if not account_id:
        pytest.skip(
            "Credentials are configured but no sf_test_account_id is set in "
            ".env -- add one real Account Id from your org to exercise this "
            "test end to end."
        )
    result = get_account(account_id)
    assert "Id" in result
    assert "Name" in result
