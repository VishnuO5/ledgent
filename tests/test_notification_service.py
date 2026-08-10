from fastapi.testclient import TestClient

from notification_service.main import app

client = TestClient(app)


def test_health() -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_send_receipt() -> None:
    response = client.post(
        "/notifications/receipt",
        json={
            "subscription_id": "sub_1001",
            "customer_email": "priya.sharma@example.com",
            "customer_name": "Priya Sharma",
            "amount_cents": 4999,
            "reason": "test refund receipt",
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["subscription_id"] == "sub_1001"
    assert body["channel"] == "EMAIL"
    assert body["status"] == "SENT"
    assert body["notification_id"]


def test_send_receipt_rejects_invalid_email() -> None:
    response = client.post(
        "/notifications/receipt",
        json={
            "subscription_id": "sub_1001",
            "customer_email": "not-an-email",
            "customer_name": "Priya Sharma",
            "amount_cents": 4999,
            "reason": "test refund receipt",
        },
    )
    assert response.status_code == 422


def test_list_notifications_for_subscription() -> None:
    client.post(
        "/notifications/receipt",
        json={
            "subscription_id": "sub_9999",
            "customer_email": "someone@example.com",
            "customer_name": "Someone Person",
            "amount_cents": 1000,
            "reason": "test",
        },
    )
    response = client.get("/notifications/sub_9999")
    assert response.status_code == 200
    body = response.json()
    assert len(body) >= 1
    assert all(n["subscription_id"] == "sub_9999" for n in body)


def test_list_notifications_for_unknown_subscription_is_empty() -> None:
    response = client.get("/notifications/does_not_exist")
    assert response.status_code == 200
    assert response.json() == []
