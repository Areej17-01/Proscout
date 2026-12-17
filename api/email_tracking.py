"""Delivery tracking endpoints (Feature 17). Clerk-authenticated, user-scoped.

GET  /api/v1/email/webhook-status
GET  /api/v1/email/stats?days=30&mode=all|test|live
POST /api/v1/dev/webhooks/resend/simulate   (ENVIRONMENT=development only)
"""

import os
import uuid
from datetime import UTC, datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from api import webhooks_resend
from api.leads import get_current_user
from database.connection import get_db
from database.models import Message, User, WebhookEvent
from schemas.email_tracking import (
    EmailRates,
    EmailStatsResponse,
    SimulateRequest,
    SimulateResponse,
    WebhookStatusResponse,
)
from services.email_events import PROVIDER, process_resend_event
from services.sequence_service import dev_mode

email_tracking_router = APIRouter(prefix="/api/v1/email", tags=["email"])
dev_webhooks_router = APIRouter(prefix="/api/v1/dev/webhooks", tags=["email"])

SIMULATED_PREFIX = "sim_"


def endpoint_url(request: Request) -> str:
    # APP_BASE_URL (your public/tunnel URL) wins; otherwise the URL this app is served on.
    base = (os.getenv("APP_BASE_URL") or "").strip().rstrip("/") or str(request.base_url).rstrip("/")
    return f"{base}/webhooks/resend"


def ratio(part: int, whole: int) -> float | None:
    return round(part / whole, 4) if whole else None


@email_tracking_router.get("/webhook-status", response_model=WebhookStatusResponse)
async def webhook_status(
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> WebhookStatusResponse:
    since = datetime.now(UTC) - timedelta(hours=24)
    mine = (
        select(WebhookEvent)
        .join(Message, Message.id == WebhookEvent.message_id)
        .where(
            WebhookEvent.provider == PROVIDER,
            Message.user_id == user.id,
            ~WebhookEvent.event_id.startswith(SIMULATED_PREFIX, autoescape=True),
        )
        .subquery()
    )
    last_event_at = await db.scalar(select(func.max(mine.c.received_at)))
    events_24h = await db.scalar(select(func.count()).select_from(mine).where(mine.c.received_at >= since))
    # Unmatched events belong to no message, so no user: this count is app-wide.
    unmatched_24h = await db.scalar(
        select(func.count(WebhookEvent.id)).where(
            WebhookEvent.provider == PROVIDER,
            WebhookEvent.matched.is_(False),
            WebhookEvent.received_at >= since,
            ~WebhookEvent.event_id.startswith(SIMULATED_PREFIX, autoescape=True),
        )
    )
    last_error = None
    rejected_at = webhooks_resend.last_rejection.get("at")
    if rejected_at and (last_event_at is None or rejected_at > last_event_at):
        last_error = f"Last request rejected: {webhooks_resend.last_rejection.get('reason')}"
    return WebhookStatusResponse(
        configured=webhooks_resend.webhook_secret() is not None,
        endpoint_url=endpoint_url(request),
        last_event_at=last_event_at,
        events_24h=events_24h or 0,
        unmatched_24h=unmatched_24h or 0,
        last_error=last_error,
    )


@email_tracking_router.get("/stats", response_model=EmailStatsResponse)
async def email_stats(
    days: int = Query(default=30, ge=1, le=365),
    mode: Literal["all", "test", "live"] = "all",
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> EmailStatsResponse:
    since = datetime.now(UTC) - timedelta(days=days)
    conditions = [
        Message.user_id == user.id,
        Message.channel == "email",
        Message.sent_at.is_not(None),
        Message.sent_at >= since,
    ]
    if mode != "all":
        conditions.append(Message.send_mode == mode)

    def count_if(condition):
        return func.count(Message.id).filter(condition)

    delivered = or_(Message.delivered_at.is_not(None), Message.opened_at.is_not(None), Message.clicked_at.is_not(None))
    row = (
        await db.execute(
            select(
                func.count(Message.id),
                count_if(delivered),
                count_if(Message.opened_at.is_not(None)),
                count_if(Message.clicked_at.is_not(None)),
                count_if(and_(Message.status == "bounced", Message.bounce_type == "hard")),
                count_if(Message.status == "complained"),
                count_if(Message.status == "failed"),
            ).where(*conditions)
        )
    ).one()
    sent, n_delivered, opened, clicked, bounced, complained, failed = (int(v or 0) for v in row)
    return EmailStatsResponse(
        days=days,
        mode=mode,
        sent=sent,
        delivered=n_delivered,
        opened=opened,
        clicked=clicked,
        bounced=bounced,
        complained=complained,
        failed=failed,
        rates=EmailRates(
            delivery=ratio(n_delivered, sent),
            open=ratio(opened, n_delivered),
            bounce=ratio(bounced, sent),
        ),
    )


def synthetic_event(kind: str, email_id: str) -> dict:
    now = datetime.now(UTC).isoformat().replace("+00:00", "Z")
    data: dict = {"email_id": email_id, "created_at": now}
    event_type = {
        "bounced_hard": "email.bounced",
        "bounced_soft": "email.bounced",
    }.get(kind, f"email.{kind}")
    if kind == "bounced_hard":
        data["bounce"] = {
            "type": "Permanent",
            "subType": "General",
            "message": "Simulated hard bounce: the mailbox does not exist.",
            "diagnosticCode": ["smtp; 550 5.1.1 user unknown"],
        }
    elif kind == "bounced_soft":
        data["bounce"] = {
            "type": "Temporary",
            "subType": "MailboxFull",
            "message": "Simulated soft bounce: the mailbox is full.",
        }
    elif kind == "clicked":
        data["click"] = {"link": "https://example.com", "timestamp": now}
    elif kind == "failed":
        data["failed"] = {"reason": "simulated_failure"}
    return {"type": event_type, "created_at": now, "data": data}


@dev_webhooks_router.post("/resend/simulate", response_model=SimulateResponse)
async def simulate_resend_event(
    body: SimulateRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> SimulateResponse:
    if not dev_mode():
        raise HTTPException(status_code=404, detail="Not found")
    message = await db.scalar(select(Message).where(Message.id == body.message_id, Message.user_id == user.id))
    if message is None:
        raise HTTPException(status_code=404, detail="Message not found")
    if not message.provider_message_id:
        raise HTTPException(status_code=409, detail="This message has not been sent through Resend yet")
    event = synthetic_event(body.event, message.provider_message_id)
    result = await process_resend_event(
        event, f"{SIMULATED_PREFIX}{uuid.uuid4()}", simulated=True, treat_as_live=body.treat_as_live
    )
    return SimulateResponse(**{"status_after": None, **result})
