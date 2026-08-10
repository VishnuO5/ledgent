from fastapi import FastAPI, HTTPException, Query

from billing_service.models import RefundRequest, RefundResult, Subscription
from billing_service.store import get_subscription, issue_refund, list_refunds_for_subscription

app = FastAPI(title="Billing Service (simulated third-party system)", version="0.1.0")


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/subscriptions/{subscription_id}", response_model=Subscription)
def read_subscription(subscription_id: str) -> Subscription:
    subscription = get_subscription(subscription_id)
    if subscription is None:
        raise HTTPException(status_code=404, detail="Subscription not found")
    return subscription


@app.post("/refunds", response_model=RefundResult)
def create_refund(payload: RefundRequest) -> RefundResult:
    subscription = get_subscription(payload.subscription_id)
    if subscription is None:
        raise HTTPException(status_code=404, detail="Subscription not found")
    return issue_refund(payload.subscription_id, payload.amount_cents, payload.reason)


@app.get("/refunds", response_model=list[RefundResult])
def read_refunds(subscription_id: str = Query(..., min_length=1)) -> list[RefundResult]:
    """
    Phase 3/6 addition: lets a caller re-read what the billing service's
    own records say actually happened for a subscription, independent of
    whatever the original request's HTTP response did or didn't deliver.
    This is the endpoint the Saga-pattern compensator
    (app/agent/reconciler.py) calls to find out whether an ambiguous
    refund attempt actually landed here, rather than trusting only the
    (possibly lost) response from the original call.
    """
    return list_refunds_for_subscription(subscription_id)
