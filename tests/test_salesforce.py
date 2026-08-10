"""
No live Salesforce calls in the test suite — these mock the client so tests
run without real credentials (important for CI, where Salesforce secrets
shouldn't be exposed anyway).
"""

from unittest.mock import MagicMock, patch

from app.integrations.salesforce import SalesforceClientError, get_account


@patch("app.integrations.salesforce.get_salesforce_client")
def test_get_account_success(mock_get_client: MagicMock) -> None:
    mock_sf = MagicMock()
    mock_sf.Account.get.return_value = {"Id": "001xx", "Name": "Acme Corp"}
    mock_get_client.return_value = mock_sf

    result = get_account("001xx")
    assert result["Name"] == "Acme Corp"


@patch("app.integrations.salesforce.get_salesforce_client")
def test_get_account_failure_raises_client_error(mock_get_client: MagicMock) -> None:
    mock_sf = MagicMock()
    mock_sf.Account.get.side_effect = Exception("boom")
    mock_get_client.return_value = mock_sf

    try:
        get_account("bad_id")
        raise AssertionError("expected SalesforceClientError")
    except SalesforceClientError:
        pass
