from datetime import datetime
from enum import Enum

from pydantic import BaseModel, EmailStr


class NotificationChannel(str, Enum):
    EMAIL = "EMAIL"


class NotificationStatus(str, Enum):
    SENT = "SENT"
    FAILED = "FAILED"


class SendReceiptRequest(BaseModel):
    subscription_id: str
    customer_email: EmailStr
    customer_name: str
    amount_cents: int
    reason: str


class SendReceiptResult(BaseModel):
    notification_id: str
    subscription_id: str
    channel: NotificationChannel
    status: NotificationStatus
    sent_at: datetime
