"""WhatsApp API (Feature 22). Clerk-authenticated (clerk-id header) and user-scoped.

GET/PUT/DELETE /api/v1/integrations/whatsapp        Twilio connection (the auth token is never returned)
POST           /api/v1/integrations/whatsapp/test   sandbox test message
GET            /api/v1/leads/{id}/whatsapp          state: contact, consent, window, thread, blockers
PUT            /api/v1/leads/{id}/whatsapp/contact
POST/DELETE    /api/v1/leads/{id}/whatsapp/consent  record consent / manual opt-out
POST           /api/v1/leads/{id}/whatsapp/suggest  AI draft (never sent)
POST           /api/v1/leads/{id}/whatsapp/send     the only way a message is sent: the user clicked Send
Dev only (ENVIRONMENT=development), no signature, no Twilio calls:
POST /api/v1/dev/whatsapp/simulate-inbound | simulate-status | expire-window
"""

import logging
import os
import re
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from agents.whatsapp_writer import suggest_reply
from api.leads import get_current_user
from database.connection import AsyncSessionLocal
from database.models import Message, User, UserIntegration, WebhookEvent
from integrations.twilio_whatsapp import Client, TwilioError, friendly_error
from services.sequence_service import dev_mode
from services.whatsapp_events import PROVIDER as EVENT_PROVIDER, handle_inbound, handle_status
from services.whatsapp_service import (
    CHANNEL,
    PROVIDER,
    LeadWhatsApp,
    WhatsAppError,
    daily_cap,
    get_integration,
    get_state,
    integration_config,
    live_blockers,
    mask_sid,
    mode,
    opt_out,
    record_consent,
    send_test_message,
    send_whatsapp,
    set_contact,
    test_numbers,
)

logger = logging.getLogger(__name__)

integration_router = APIRouter(prefix="/api/v1/integrations", tags=["whatsapp"])
lead_whatsapp_router = APIRouter(prefix="/api/v1/leads", tags=["whatsapp"])
dev_whatsapp_router = APIRouter(prefix="/api/v1/dev/whatsapp", tags=["whatsapp"])

SID_RE = re.compile(r"^AC[0-9a-fA-F]{32}$")
SENDER_RE = re.compile(r"^whatsapp:\+[1-9]\d{7,14}$")
TOKEN_RE = re.compile(r"^[A-Za-z0-9]{16,64}$")


# ------------------------------------------------------------------------------ schemas


class ConnectRequest(BaseModel):
    account_sid: str = Field(max_length=64)
    auth_token: str = Field(max_length=128)
    from_number: str = Field(default="whatsapp:+14155238886", max_length=40)


class ContactRequest(BaseModel):
    phone: str = Field(max_length=40)


class ConsentRequest(BaseModel):
    source: Literal["contact_asked", "opt_in_form", "self_test"]
    note: str | None = Field(default=None, max_length=500)


class SendRequest(BaseModel):
    text: str = Field(max_length=4000)
    suggested_from_ai: bool = False


class SimInboundRequest(BaseModel):
    lead_id: UUID
    text: str = Field(min_length=1, max_length=1600)


class SimStatusRequest(BaseModel):
    message_id: UUID
    status: Literal["sent", "delivered", "read", "failed", "undelivered"]
    error_code: int | None = None


class LeadRequest(BaseModel):
    lead_id: UUID


def _http(exc: WhatsAppError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.detail)


def _base_url(request: Request) -> str:
    return (os.getenv("APP_BASE_URL") or "").strip().rstrip("/") or str(request.base_url).rstrip("/")


# -------------------------------------------------------------------------- integration


async def _webhook_stats(user_id: UUID) -> dict[str, Any]:
    since = datetime.now(UTC) - timedelta(hours=24)
    mine = (
        WebhookEvent.provider == EVENT_PROVIDER,
        WebhookEvent.summary["user_id"].as_string() == str(user_id),
        func.coalesce(WebhookEvent.summary["simulated"].as_string(), "false") != "true",
    )
    async with AsyncSessionLocal() as db:
        last = await db.scalar(select(func.max(WebhookEvent.received_at)).where(*mine))
        count = await db.scalar(select(func.count(WebhookEvent.id)).where(*mine, WebhookEvent.received_at >= since))
    return {"last_event_at": last, "events_24h": int(count or 0)}


async def _integration_payload(request: Request, user: User) -> dict[str, Any]:
    async with AsyncSessionLocal() as db:
        row = await get_integration(db, user.id)
    config = integration_config(row)
    base = _base_url(request)
    return {
        "connected": config is not None,
        "account_name": config.get("account_name") if config else None,
        "account_sid_masked": mask_sid(config.get("account_sid")) if config else None,
        "from_number": config.get("from_number") if config else None,
        "mode": mode(),
        "daily_cap": daily_cap(),
        "test_numbers_count": len(test_numbers()),
        "live_blockers": live_blockers(config),
        "public_url_set": bool((os.getenv("APP_BASE_URL") or "").strip()),
        "webhook": {
            "inbound_url": f"{base}/webhooks/twilio/whatsapp",
            "status_url": f"{base}/webhooks/twilio/whatsapp/status",
            **(await _webhook_stats(user.id)),
        },
    }


@integration_router.get("/whatsapp")
async def get_whatsapp_integration(request: Request, user: User = Depends(get_current_user)) -> dict[str, Any]:
    return await _integration_payload(request, user)


@integration_router.put("/whatsapp")
async def put_whatsapp_integration(
    payload: ConnectRequest, request: Request, user: User = Depends(get_current_user)
) -> dict[str, Any]:
    sid = payload.account_sid.strip()
    token = payload.auth_token.strip()
    sender = re.sub(r"\s", "", payload.from_number or "")
    if not SID_RE.match(sid):
        raise HTTPException(status_code=400, detail="The Account SID starts with AC followed by 32 letters and numbers")
    if not TOKEN_RE.match(token):
        raise HTTPException(status_code=400, detail="That does not look like a Twilio Auth Token")
    if not SENDER_RE.match(sender):
        raise HTTPException(status_code=400, detail="The sender must look like whatsapp:+14155238886")
    try:
        account = await Client(sid, token).verify()
    except TwilioError as exc:
        if exc.status in (401, 403, 404) or exc.code == 20003:
            raise HTTPException(status_code=400, detail=friendly_error(20003)) from None
        logger.info("[WhatsApp] verify failed status=%s code=%s", exc.status, exc.code)
        raise HTTPException(status_code=502, detail="Could not reach Twilio. Try again in a moment.") from None
    if account.get("status") and account["status"] != "active":
        raise HTTPException(status_code=400, detail=f"This Twilio account is {account['status']}")
    config = {
        "account_sid": sid,
        "auth_token": token,
        "from_number": sender,
        "account_name": (account.get("friendly_name") or "")[:64] or None,
        "account_type": account.get("type"),
        "verified_at": datetime.now(UTC).isoformat(),
    }
    async with AsyncSessionLocal() as db:
        row = await get_integration(db, user.id)
        if row is None:
            db.add(UserIntegration(user_id=user.id, provider=PROVIDER, config=config, enabled=True))
        else:
            row.config = config
            row.enabled = True
            row.updated_at = datetime.now(UTC)
        await db.commit()
    logger.info("[WhatsApp] connected account=%s", mask_sid(sid))
    return await _integration_payload(request, user)


@integration_router.delete("/whatsapp", status_code=status.HTTP_204_NO_CONTENT)
async def delete_whatsapp_integration(user: User = Depends(get_current_user)) -> Response:
    async with AsyncSessionLocal() as db:
        row = await get_integration(db, user.id)
        if row is not None:
            await db.delete(row)
            await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@integration_router.post("/whatsapp/test")
async def test_whatsapp(user: User = Depends(get_current_user)) -> dict[str, Any]:
    try:
        return await send_test_message(user.id)
    except WhatsAppError as exc:
        raise _http(exc) from None


# --------------------------------------------------------------------------------- lead


@lead_whatsapp_router.get("/{lead_id}/whatsapp")
async def lead_whatsapp(lead_id: UUID, user: User = Depends(get_current_user)) -> dict[str, Any]:
    try:
        return await get_state(user.id, lead_id)
    except WhatsAppError as exc:
        raise _http(exc) from None


@lead_whatsapp_router.put("/{lead_id}/whatsapp/contact")
async def put_contact(lead_id: UUID, payload: ContactRequest, user: User = Depends(get_current_user)) -> dict[str, Any]:
    try:
        await set_contact(user.id, lead_id, payload.phone)
        return await get_state(user.id, lead_id)
    except WhatsAppError as exc:
        raise _http(exc) from None


@lead_whatsapp_router.post("/{lead_id}/whatsapp/consent")
async def post_consent(lead_id: UUID, payload: ConsentRequest, user: User = Depends(get_current_user)) -> dict[str, Any]:
    try:
        await record_consent(user.id, lead_id, payload.source, payload.note)
        return await get_state(user.id, lead_id)
    except WhatsAppError as exc:
        raise _http(exc) from None


@lead_whatsapp_router.delete("/{lead_id}/whatsapp/consent")
async def delete_consent(lead_id: UUID, user: User = Depends(get_current_user)) -> dict[str, Any]:
    try:
        await opt_out(user.id, lead_id, manual=True)
        return await get_state(user.id, lead_id)
    except WhatsAppError as exc:
        raise _http(exc) from None


@lead_whatsapp_router.post("/{lead_id}/whatsapp/suggest")
async def post_suggest(lead_id: UUID, user: User = Depends(get_current_user)) -> dict[str, Any]:
    try:
        return await suggest_reply(user.id, lead_id)
    except WhatsAppError as exc:
        raise _http(exc) from None


@lead_whatsapp_router.post("/{lead_id}/whatsapp/send")
async def post_send(lead_id: UUID, payload: SendRequest, user: User = Depends(get_current_user)) -> dict[str, Any]:
    try:
        result = await send_whatsapp(user.id, lead_id, payload.text, payload.suggested_from_ai)
        return {**result, "state": await get_state(user.id, lead_id)}
    except WhatsAppError as exc:
        raise _http(exc) from None


# ---------------------------------------------------------------------------------- dev


def _require_dev() -> None:
    if not dev_mode():
        raise HTTPException(status_code=404, detail="Not found")


async def _lead_contact(user_id: UUID, lead_id: UUID) -> LeadWhatsApp:
    async with AsyncSessionLocal() as db:
        contact = await db.scalar(select(LeadWhatsApp).where(LeadWhatsApp.user_id == user_id, LeadWhatsApp.lead_id == lead_id))
    if contact is None:
        raise HTTPException(status_code=400, detail="Add the contact's WhatsApp number first")
    return contact


@dev_whatsapp_router.post("/simulate-inbound")
async def simulate_inbound(payload: SimInboundRequest, user: User = Depends(get_current_user)) -> dict[str, Any]:
    _require_dev()
    contact = await _lead_contact(user.id, payload.lead_id)
    result = await handle_inbound(
        user.id,
        {"MessageSid": f"sim_{uuid.uuid4().hex}", "From": f"whatsapp:{contact.phone_e164}", "Body": payload.text},
        simulated=True,
    )
    return {**result, "state": await get_state(user.id, payload.lead_id)}


@dev_whatsapp_router.post("/simulate-status")
async def simulate_status(payload: SimStatusRequest, user: User = Depends(get_current_user)) -> dict[str, Any]:
    _require_dev()
    async with AsyncSessionLocal() as db:
        message = await db.scalar(
            select(Message).where(
                Message.id == payload.message_id,
                Message.user_id == user.id,
                Message.channel == CHANNEL,
                Message.direction == "outbound",
            )
        )
    if message is None or not message.provider_message_id:
        raise HTTPException(status_code=404, detail="WhatsApp message not found")
    fields: dict[str, Any] = {"MessageSid": message.provider_message_id, "MessageStatus": payload.status}
    if payload.status in ("failed", "undelivered"):
        fields["ErrorCode"] = str(payload.error_code or 63016)
    result = await handle_status(user.id, fields, simulated=True)
    return {**result, "state": await get_state(user.id, message.lead_id)}


@dev_whatsapp_router.post("/expire-window")
async def expire_window(payload: LeadRequest, user: User = Depends(get_current_user)) -> dict[str, Any]:
    _require_dev()
    async with AsyncSessionLocal() as db:
        contact = await db.scalar(
            select(LeadWhatsApp).where(LeadWhatsApp.user_id == user.id, LeadWhatsApp.lead_id == payload.lead_id).with_for_update()
        )
        if contact is None:
            raise HTTPException(status_code=400, detail="Add the contact's WhatsApp number first")
        contact.last_inbound_at = datetime.now(UTC) - timedelta(hours=25)
        await db.commit()
    return {"ok": True, "state": await get_state(user.id, payload.lead_id)}
