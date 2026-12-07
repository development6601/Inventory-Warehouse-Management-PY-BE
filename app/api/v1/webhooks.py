from __future__ import annotations

import json
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.orm import Session

from app.database.connection import get_db
from app.schemas.payments import StripeWebhookResponse
from app.services import payment_service, stripe_service

router = APIRouter(prefix="/webhooks", tags=["Webhooks"])


@router.post(
    "/stripe",
    response_model=StripeWebhookResponse,
    summary="Stripe webhook",
    description=(
        "Called by Stripe only. Verifies the `Stripe-Signature` header against the "
        "raw body, then marks payments paid and deducts stock. No JWT."
    ),
)
async def stripe_webhook(
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    stripe_signature: Annotated[str | None, Header(alias="Stripe-Signature")] = None,
):
    # Raw bytes are required: the signature covers the exact payload Stripe sent.
    payload = await request.body()
    stripe_service.construct_webhook_event(payload, stripe_signature)
    try:
        event = json.loads(payload)
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid webhook payload.",
        ) from None
    if not isinstance(event, dict):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid webhook payload.",
        )
    return await run_in_threadpool(payment_service.process_stripe_event, db, event)
