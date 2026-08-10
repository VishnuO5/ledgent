from datetime import datetime
from enum import Enum

from pydantic import BaseModel


class SubscriptionStatus(str, Enum):
    ACTIVE = "ACTIVE"
    CANCELLED = "CANCELLED"
    RENEWED = "RENEWED"


class Subscription(BaseModel):
    id: str
    customer_id: str
    customer_name: str
    customer_email: str
    status: SubscriptionStatus
    amount_cents: int
    updated_at: datetime


class RefundRequest(BaseModel):
    subscription_id: str
    amount_cents: int
    reason: str


class RefundResult(BaseModel):
    refund_id: str
    subscription_id: str
    amount_cents: int
    status: str
    created_at: datetime
