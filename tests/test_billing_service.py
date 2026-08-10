from fastapi.testclient import TestClient

from billing_service.main import app

client = TestClient(app)


def test_health() -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_read_existing_subscription() -> None:
    response = client.get("/subscriptions/sub_1001")
    assert response.status_code == 200
    body = response.json()
    assert body["id"] == "sub_1001"
    assert body["status"] == "ACTIVE"


def test_read_missing_subscription() -> None:
    response = client.get("/subscriptions/does_not_exist")
    assert response.status_code == 404


def test_issue_refund() -> None:
    response = client.post(
        "/refunds",
        json={"subscription_id": "sub_1001", "amount_cents": 4999, "reason": "test refund"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["subscription_id"] == "sub_1001"
    assert body["status"] == "COMPLETED"


def test_refund_missing_subscription() -> None:
    response = client.post(
        "/refunds",
        json={"subscription_id": "nope", "amount_cents": 100, "reason": "test"},
    )
    assert response.status_code == 404
