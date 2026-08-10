from fastapi import FastAPI

from notification_service.models import SendReceiptRequest, SendReceiptResult
from notification_service.store import list_notifications_for_subscription, send_receipt

app = FastAPI(title="Notification Service (simulated third-party system)", version="0.1.0")


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.post("/notifications/receipt", response_model=SendReceiptResult)
def create_receipt_notification(payload: SendReceiptRequest) -> SendReceiptResult:
    return send_receipt(payload)


@app.get("/notifications/{subscription_id}", response_model=list[SendReceiptResult])
def read_notifications(subscription_id: str) -> list[SendReceiptResult]:
    return list_notifications_for_subscription(subscription_id)
