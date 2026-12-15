"""Resend delivery events -> message tracking fields (Feature 17).

process_resend_event() is the only entry point. It is used by the public
webhook route and by the development simulator.

Rules
- Idempotent: the webhook_events row (unique provider + svix-id) is inserted in
  the same transaction as the message update, so a redelivered event is a no-op.
- Status only moves forward: sent 1 < delivered 2 < opened 3 < clicked 4 <
  replied 5. bounced, complained and failed are final and never overwritten.
  Timestamps and counters are filled even when the status does not move.
- Opens and clicks are recorded only. They never trigger any automation.
- Side effects (suppress the contact, stop the sequence, Slack alert) run only
  for live messages (or treat_as_live from the simulator), only for a hard
  bounce, a spam complaint or a suppressed event, and only on the event that
  first moved the message into that final state.

Payload notes (checked against Resend's webhook docs)
- The event time is the envelope's created_at. data.created_at is when the
  EMAIL was created, so it is not used as the event time. For clicks,
  data.click.timestamp is preferred.
- Bounce: data.bounce = {type: "Permanent" | "Temporary" | ..., subType,
  message, diagnosticCode: [..]}.
- Failed: data.failed.reason. Suppressed: data.suppressed = {type, message}.
"""

import logging
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError

from database.connection import AsyncSessionLocal
from database.models import EmailSuppression, Lead, Message, WebhookEvent
from services import sequence_service
from services.notifier import notify_bg

logger = logging.getLogger(__name__)

PROVIDER = "resend"
STATUS_RANK = {"sent": 1, "delivered": 2, "opened": 3, "clicked": 4, "replied": 5}
FINAL_STATUSES = ("bounced", "complained", "failed")
SUPPRESSED_MESSAGE = "Recipient is on Resend's suppression list"
TEXT_LIMIT = 500


def parse_time(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def event_time(event: dict[str, Any], data: dict[str, Any]) -> datetime:
    click = data.get("click") if isinstance(data.get("click"), dict) else {}
    return parse_time(click.get("timestamp")) or parse_time(event.get("created_at")) or datetime.now(UTC)


def clip(value: Any) -> str | None:
    text = " ".join(str(value or "").split())
    return text[:TEXT_LIMIT] or None


def bounce_details(data: dict[str, Any]) -> tuple[str, str | None]:
    """(raw bounce type, readable message)."""
    bounce = data.get("bounce") if isinstance(data.get("bounce"), dict) else {}
    raw_type = str(bounce.get("type") or "").strip()
    message = bounce.get("message")
    if not message:
        codes = bounce.get("diagnosticCode") or bounce.get("diagnostic_code")
        if isinstance(codes, list) and codes:
            message = codes[0]
        elif isinstance(codes, str):
            message = codes
    return raw_type, clip(message)


def move_status(message: Message, new_status: str) -> bool:
    """Forward-only status change. Returns True when the status changed."""
    current = message.status
    if current in FINAL_STATUSES:
        return False
    if new_status in FINAL_STATUSES:
        message.status = new_status
        return True
    if current not in STATUS_RANK:
        return False  # not a sent message (should not happen); leave it alone
    if STATUS_RANK[new_status] > STATUS_RANK[current]:
        message.status = new_status
        return True
    return False


def apply_event(message: Message, event_type: str, data: dict[str, Any], at: datetime) -> tuple[bool, str | None]:
    """Update the message for one event. Returns (changed_status, side_effect_reason)."""
    changed = False
    side_effect: str | None = None

    if event_type == "email.delivered":
        if message.delivered_at is None:
            message.delivered_at = at
        changed = move_status(message, "delivered")
    elif event_type == "email.opened":
        message.open_count = int(message.open_count or 0) + 1
        if message.opened_at is None:
            message.opened_at = at
        changed = move_status(message, "opened")
    elif event_type == "email.clicked":
        message.click_count = int(message.click_count or 0) + 1
        if message.clicked_at is None:
            message.clicked_at = at
        changed = move_status(message, "clicked")
    elif event_type == "email.bounced":
        raw_type, text = bounce_details(data)
        if raw_type.lower() == "permanent":
            changed = move_status(message, "bounced")
            if changed:
                message.bounced_at = at
                message.bounce_type = "hard"
                message.bounce_message = text
                side_effect = "bounced"
        elif message.status not in FINAL_STATUSES:
            # Soft / transient bounce: record it, keep the status.
            message.bounce_type = (raw_type.lower() or "soft")[:50]
            message.bounce_message = text
    elif event_type == "email.complained":
        changed = move_status(message, "complained")
        if changed:
            message.complained_at = at
            side_effect = "complained"
    elif event_type == "email.failed":
        changed = move_status(message, "failed")
        if changed:
            failed = data.get("failed") if isinstance(data.get("failed"), dict) else {}
            message.send_error = clip(failed.get("reason") or data.get("reason") or "Resend could not send this email")
    elif event_type == "email.suppressed":
        changed = move_status(message, "failed")
        if changed:
            message.bounce_type = "suppressed"
            message.bounce_message = SUPPRESSED_MESSAGE
            side_effect = "bounced"
    # email.sent, email.delivery_delayed and everything else: record only.

    if message.last_event_at is None or at >= message.last_event_at:
        message.last_event_type = event_type.removeprefix("email.")[:50]
        message.last_event_at = at
    return changed, side_effect


async def live_side_effects(db, message: Message, lead: Lead | None, reason: str) -> list[str]:
    actions: list[str] = []
    contact_email = lead.contact_email if lead else None
    # Live: suppress the address that actually bounced. A test message (simulator
    # "treat as live") went to your own test inbox, so use the lead's contact.
    raw = (message.sent_to or contact_email) if message.send_mode == "live" else contact_email
    address = (raw or "").strip().lower()
    if address:
        await db.execute(
            pg_insert(EmailSuppression)
            .values(user_id=message.user_id, email=address, reason=reason)
            .on_conflict_do_nothing(constraint="uq_email_suppression_user_email")
        )
        actions.append("suppressed")
        logger.info("[Webhook] suppressed contact for message=%s reason=%s", message.id, reason)
    sequence = await sequence_service.open_sequence_for_lead(db, message.lead_id)
    if sequence is not None:
        await sequence_service.stop_sequence(db, sequence, reason)
        actions.append("sequence_stopped")
    return actions


def slack_reason(lead: Lead | None, reason: str) -> str:
    who = (lead.contact_name if lead else None) or "the contact"
    company = (lead.company_name if lead else None) or "their company"
    if reason == "complained":
        return f"Email to {who} at {company} was marked as spam; contact suppressed"
    return f"Email to {who} at {company} bounced; contact suppressed"


async def process_resend_event(
    event: dict[str, Any],
    svix_id: str,
    simulated: bool = False,
    treat_as_live: bool = False,
) -> dict[str, Any]:
    event_type = str(event.get("type") or "")[:100]
    data = event.get("data") if isinstance(event.get("data"), dict) else {}
    email_id = str(data.get("email_id") or "").strip()

    async with AsyncSessionLocal() as db:
        row = WebhookEvent(
            provider=PROVIDER,
            event_id=svix_id[:255],
            type=event_type or None,
            matched=False,
            summary={"simulated": simulated, "treat_as_live": treat_as_live},
        )
        db.add(row)
        try:
            await db.flush()
        except IntegrityError:
            await db.rollback()
            return {"duplicate": True, "matched": False, "actions": []}

        message = None
        if email_id:
            message = await db.scalar(
                select(Message).where(Message.provider_message_id == email_id).limit(1).with_for_update()
            )
        if message is None:
            row.processed_at = datetime.now(UTC)
            row.error = None if email_id else "No email_id in payload"
            await db.commit()
            return {"duplicate": False, "matched": False, "status_after": None, "actions": []}

        row.matched = True
        row.message_id = message.id
        status_before = message.status
        at = event_time(event, data)
        changed, side_effect = apply_event(message, event_type, data, at)

        actions: list[str] = []
        lead = None
        live = message.send_mode == "live" or treat_as_live
        if side_effect and changed and live:
            lead = await db.scalar(select(Lead).where(Lead.id == message.lead_id))
            actions = await live_side_effects(db, message, lead, side_effect)
        elif side_effect and changed:
            actions.append("test_mode_no_side_effects")

        row.processed_at = datetime.now(UTC)
        row.summary = {
            **(row.summary or {}),
            "status_before": status_before,
            "status_after": message.status,
            "actions": actions,
        }
        message_id, user_id, lead_id, status_after = message.id, message.user_id, message.lead_id, message.status
        await db.commit()

    if "suppressed" in actions or "sequence_stopped" in actions:
        notify_bg(
            "send_problem",
            user_id,
            {"reason": slack_reason(lead, side_effect or "bounced"), "lead_id": str(lead_id), "message_id": str(message_id)},
        )
        actions.append("slack_alert")

    return {"duplicate": False, "matched": True, "status_after": status_after, "actions": actions}
