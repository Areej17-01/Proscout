"""Inbound WhatsApp messages and delivery status callbacks (Feature 22).

Used by the public Twilio webhooks (api/webhooks_twilio.py) and the dev
simulator. Field names checked against Twilio's docs:
- Inbound: MessageSid, AccountSid, From ("whatsapp:+E164"), To, Body,
  NumMedia, ProfileName, WaId (SmsSid / SmsMessageSid are deprecated copies of
  MessageSid).
- Status: MessageSid, MessageStatus, ErrorCode, AccountSid, From, To. There is
  no ErrorMessage field; WhatsApp failures may carry ChannelStatusMessage.
  Callbacks can arrive out of order, so status only moves forward.

Idempotency: a webhook_events row (provider "twilio", event_id MessageSid for
inbound, "{MessageSid}:{MessageStatus}" for status) is inserted in the same
transaction as the change, so a retried webhook is a no-op.
No phone number or message body is ever stored in webhook_events or logged.
"""

import asyncio
import logging
import re
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from database.connection import AsyncSessionLocal
from database.models import Lead, Message, WebhookEvent
from integrations.twilio_whatsapp import friendly_error
from services import sequence_service
from services.memory_service import add_memory, analyze_reply, memory_bg
from services.whatsapp_service import (
    CHANNEL,
    STATUS_RANK,
    LeadWhatsApp,
    is_opt_out,
    mode,
    normalize_phone,
)

logger = logging.getLogger(__name__)

PROVIDER = "twilio"
JOIN_RE = re.compile(r"^join\s+\S+(\s+\S+)?$", re.IGNORECASE)
NO_OUTCOME_STATUSES = ("replied", "meeting_booked", "lost")
IGNORED_STATUSES = ("queued", "accepted", "sending", "scheduled", "canceled", "receiving", "received", "partially_delivered")
FAILED_STATUSES = ("failed", "undelivered")
BODY_MAX = 4000

_tasks: set[asyncio.Task] = set()


def _background(coroutine: Any) -> None:
    task = asyncio.get_running_loop().create_task(coroutine)
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


async def _claim_event(db: Any, event_id: str, kind: str, summary: dict[str, Any]) -> UUID | None:
    """Insert the webhook_events row; None means this event was already processed."""
    return await db.scalar(
        pg_insert(WebhookEvent)
        .values(provider=PROVIDER, event_id=event_id[:255], type=kind, matched=False, summary=summary)
        .on_conflict_do_nothing(constraint="uq_webhook_event_provider_event")
        .returning(WebhookEvent.id)
    )


async def _finish_event(db: Any, event_row: UUID, matched: bool, message_id: Any = None, extra: dict | None = None) -> None:
    row = await db.get(WebhookEvent, event_row)
    if row is None:
        return
    row.matched = matched
    row.message_id = message_id
    row.processed_at = datetime.now(UTC)
    if extra:
        row.summary = {**(row.summary or {}), **extra}


async def handle_inbound(user_id: UUID, payload: dict[str, Any], simulated: bool = False) -> dict[str, Any]:
    """One inbound WhatsApp message for this user. Returns a small result (no phone, no body)."""
    sid = str(payload.get("MessageSid") or payload.get("SmsMessageSid") or "").strip()
    if not sid:
        return {"matched": False, "ignored": "no MessageSid"}
    body = str(payload.get("Body") or "").replace("\x00", "").strip()[:BODY_MAX]
    now = datetime.now(UTC)
    try:
        phone = normalize_phone(payload.get("From"))
    except ValueError:
        phone = None

    analyze_message: Message | None = None
    lead_id: UUID | None = None
    async with AsyncSessionLocal() as db:
        event_row = await _claim_event(db, sid, "inbound", {"user_id": str(user_id), "simulated": simulated})
        if event_row is None:
            return {"matched": False, "duplicate": True}
        contact = None
        if phone:
            contact = await db.scalar(
                select(LeadWhatsApp)
                .where(LeadWhatsApp.user_id == user_id, LeadWhatsApp.phone_e164 == phone)
                .with_for_update()
            )
        if contact is None:
            await _finish_event(db, event_row, False, extra={"result": "unmatched"})
            await db.commit()
            logger.info("[WhatsApp] inbound matched=False optout=False")
            return {"matched": False}

        lead_id = contact.lead_id
        contact.last_inbound_at = now
        contact.updated_at = now
        if contact.consent_status == "none":  # they messaged first; an opt-out is never flipped back
            contact.consent_status = "opted_in"
            contact.consent_source = "inbound_message"
            contact.consent_at = now

        lead = await db.scalar(select(Lead).where(Lead.id == lead_id).with_for_update())
        result: dict[str, Any] = {"matched": True, "lead_id": str(lead_id)}

        if mode() in ("sandbox", "dry_run") and JOIN_RE.match(body):
            await _finish_event(db, event_row, True, extra={"result": "sandbox_join"})
            await db.commit()
            logger.info("[WhatsApp] inbound matched=True optout=False join=True")
            return {**result, "join": True}

        opted_out = is_opt_out(body)
        message = Message(
            lead_id=lead_id,
            campaign_id=lead.campaign_id if lead else None,
            user_id=user_id,
            channel=CHANNEL,
            direction="inbound",
            body=body or "(no text)",
            status="replied",
            replied_at=now,
            provider_message_id=sid,
            meta={"opt_out": True} if opted_out else {"simulated": True} if simulated else None,
        )
        db.add(message)
        await db.flush()

        if opted_out:
            contact.consent_status = "opted_out"
            contact.opted_out_at = now
            await _finish_event(db, event_row, True, message.id, {"result": "opt_out"})
            await db.commit()
            memory_bg("note", user_id, lead_id, "Contact opted out of WhatsApp", channel=CHANNEL)
            logger.info("[WhatsApp] inbound matched=True optout=True")
            return {**result, "opt_out": True, "message_id": str(message.id)}

        stopped = False
        if lead is not None and lead.status not in NO_OUTCOME_STATUSES:
            stopped = await sequence_service.record_outcome(db, lead, "replied") is not None
            result["marked_replied"] = True
        await _finish_event(db, event_row, True, message.id, {"result": "reply"})
        await db.commit()
        analyze_message = message
        result.update({"message_id": str(message.id), "sequence_stopped": stopped})

    logger.info("[WhatsApp] inbound matched=True optout=False")
    if analyze_message is not None:
        # The LLM is slow: Twilio gets its 200 now, the intent is added in the background.
        _background(_analyze_and_remember(user_id, lead_id, analyze_message.id, body, now))
    return result


async def _analyze_and_remember(user_id: UUID, lead_id: UUID, message_id: UUID, body: str, when: datetime) -> None:
    try:
        analysis = await analyze_reply(user_id, lead_id, body)  # reply text is delimited inside analyze_reply
        async with AsyncSessionLocal() as db:
            message = await db.get(Message, message_id)
            if message is not None:
                message.meta = {**(message.meta or {}), "reply_analysis": analysis}
                await db.commit()
        await add_memory(
            user_id,
            lead_id,
            "reply",
            "inbound",
            body,
            {
                "intent": analysis["intent"],
                "sentiment": analysis["sentiment"],
                "objection_type": analysis["objection_type"],
                "summary": analysis["summary"],
                "message_id": str(message_id),
            },
            when,
            source_message_id=message_id,
            channel=CHANNEL,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("[WhatsApp] reply analysis failed: %s", type(exc).__name__)


def apply_status(message: Message, status: str, error_code: Any, channel_message: Any, at: datetime) -> bool:
    """Forward-only update. Returns True when the message changed."""
    if message.status == "failed":
        return False
    if status in FAILED_STATUSES:
        message.status = "failed"
        message.send_error = friendly_error(error_code, channel_message)
        return True
    target = {"delivered": "delivered", "read": "opened"}.get(status)
    if target is None:
        return False
    changed = False
    if message.delivered_at is None:
        message.delivered_at = at  # a read message was delivered
        changed = True
    if target == "opened" and message.opened_at is None:
        message.opened_at = at
        changed = True
    if STATUS_RANK.get(target, 0) > STATUS_RANK.get(message.status, 0):
        message.status = target
        changed = True
    return changed


async def handle_status(user_id: UUID, payload: dict[str, Any], simulated: bool = False) -> dict[str, Any]:
    sid = str(payload.get("MessageSid") or payload.get("SmsSid") or "").strip()
    status = str(payload.get("MessageStatus") or payload.get("SmsStatus") or "").strip().lower()
    if not sid or not status:
        return {"matched": False, "ignored": "missing MessageSid or MessageStatus"}
    now = datetime.now(UTC)
    async with AsyncSessionLocal() as db:
        event_row = await _claim_event(
            db, f"{sid}:{status}", "status", {"user_id": str(user_id), "status": status, "simulated": simulated}
        )
        if event_row is None:
            return {"matched": False, "duplicate": True}
        message = await db.scalar(
            select(Message)
            .where(
                Message.provider_message_id == sid,
                Message.user_id == user_id,
                Message.channel == CHANNEL,
                Message.direction == "outbound",
            )
            .with_for_update()
        )
        changed = False
        if message is not None and status not in IGNORED_STATUSES and status != "sent":
            changed = apply_status(message, status, payload.get("ErrorCode"), payload.get("ChannelStatusMessage"), now)
        await _finish_event(db, event_row, message is not None, message.id if message else None)
        await db.commit()
    logger.info("[WhatsApp] status %s -> %s", sid[:6] + "..." + sid[-4:] if len(sid) > 12 else sid, status)
    return {"matched": message is not None, "changed": changed, "status": message.status if message else None}
