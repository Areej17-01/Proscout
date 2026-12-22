"""WhatsApp as a consent-based, user-triggered conversation channel (Feature 22).

Compliance rules enforced here (never in the UI only):
- Send only to a lead whose consent_status is "opted_in".
- Free-form messages only within 24 hours of the contact's last inbound
  message. Templates (ContentSid) are not supported, so outside the window the
  send is blocked.
- One-to-one and user-triggered: send_whatsapp() is called only from the API
  when the user clicks Send. Nothing schedules, batches or auto-sends.
- Phone numbers come only from manual entry or inbound messages. They never go
  into LLM prompts, vector metadata or logs (logs show ***last4 only).

Modes (WHATSAPP_MODE): dry_run (default, no Twilio call), sandbox (real
Twilio sandbox, only WHATSAPP_TEST_NUMBERS), live (refused until a registered
sender is connected).
"""

import logging
import os
import re
import uuid
from datetime import UTC, datetime, timedelta
from time import perf_counter
from typing import Any
from uuid import UUID

from sqlalchemy import Column, DateTime, ForeignKey, String, Text, UniqueConstraint, func, select, text
from sqlalchemy.dialects.postgresql import UUID as PG_UUID

from database.connection import AsyncSessionLocal, Base
from database.models import AgentRun, Lead, Message, UserIntegration
from integrations.twilio_whatsapp import SANDBOX_SENDER, Client, TwilioError, friendly_error
from services.memory_service import memory_bg

logger = logging.getLogger(__name__)

PROVIDER = "twilio_whatsapp"
CHANNEL = "whatsapp"
MODES = ("dry_run", "sandbox", "live")
WINDOW = timedelta(hours=24)
TEXT_MAX = 1000
NOTE_MIN = 10
DEFAULT_CAP = 20
CONSENT_STATUSES = ("none", "opted_in", "opted_out")
CONSENT_SOURCES = ("contact_asked", "opt_in_form", "self_test")  # inbound_message is set by the webhook only
NOTE_REQUIRED = ("contact_asked", "opt_in_form")
PHONE_RE = re.compile(r"^\+[1-9]\d{7,14}$")
OPT_OUT_KEYWORDS = ("stop", "stopall", "unsubscribe", "cancel", "end", "quit", "opt out", "optout")
STATUS_RANK = {"sent": 1, "delivered": 2, "opened": 3}

WINDOW_CLOSED = "Window closed: WhatsApp requires an approved template, which Proscout does not support yet"
LIVE_NEEDS_SENDER = "Live mode needs a registered WhatsApp sender. The Twilio sandbox number cannot be used live"
LIVE_NEEDS_INTEGRATION = "Live mode needs a connected Twilio account with a registered WhatsApp sender"


class LeadWhatsApp(Base):
    """WhatsApp contact and consent for one lead. Table from migration d3f8a1c6e042."""

    __tablename__ = "lead_whatsapp"
    __table_args__ = (
        UniqueConstraint("lead_id", name="uq_lead_whatsapp_lead"),
        UniqueConstraint("user_id", "phone_e164", name="uq_lead_whatsapp_user_phone"),
    )

    id = Column(PG_UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    user_id = Column(PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    lead_id = Column(PG_UUID(as_uuid=True), ForeignKey("leads.id", ondelete="CASCADE"), nullable=False)
    phone_e164 = Column(String(20), nullable=False)
    consent_status = Column(String(20), nullable=False, server_default="none", default="none")
    consent_source = Column(String(30), nullable=True)
    consent_note = Column(Text, nullable=True)
    consent_at = Column(DateTime(timezone=True), nullable=True)
    opted_out_at = Column(DateTime(timezone=True), nullable=True)
    last_inbound_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())


class WhatsAppError(Exception):
    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


# ------------------------------------------------------------------------------ settings


def mode() -> str:
    """WHATSAPP_MODE; blank means dry_run. An unknown value is returned as-is and blocks sending."""
    return (os.getenv("WHATSAPP_MODE") or "dry_run").strip().lower()


def daily_cap() -> int:
    try:
        return max(0, int((os.getenv("WHATSAPP_DAILY_SEND_CAP") or "").strip() or DEFAULT_CAP))
    except ValueError:
        return DEFAULT_CAP


def test_numbers() -> list[str]:
    numbers = []
    for raw in (os.getenv("WHATSAPP_TEST_NUMBERS") or "").split(","):
        try:
            numbers.append(normalize_phone(raw))
        except ValueError:
            continue
    return numbers


def app_base_url() -> str | None:
    return (os.getenv("APP_BASE_URL") or "").strip().rstrip("/") or None


def status_callback_url() -> str | None:
    base = app_base_url()
    return f"{base}/webhooks/twilio/whatsapp/status" if base else None


def mask_phone(phone: str | None) -> str:
    digits = re.sub(r"\D", "", phone or "")
    return f"***{digits[-4:]}" if digits else "***"


def mask_sid(sid: str | None) -> str | None:
    return f"{sid[:2]}...{sid[-4:]}" if sid and len(sid) > 6 else None


def normalize_phone(raw: Any) -> str:
    """E.164 or ValueError. Never guesses a country code."""
    value = re.sub(r"[\s\-().]", "", str(raw or ""))
    if value.lower().startswith("whatsapp:"):
        value = value[len("whatsapp:"):]
    if value.startswith("00"):
        value = "+" + value[2:]
    if not PHONE_RE.match(value):
        raise ValueError("Enter the number in international format with a + and country code, like +923001234567")
    return value


def is_opt_out(body: str | None) -> bool:
    words = " ".join((body or "").strip().lower().split())
    return any(words == keyword or words.startswith(keyword + " ") for keyword in OPT_OUT_KEYWORDS)


def integration_config(row: UserIntegration | None) -> dict[str, Any] | None:
    if row is None or not row.enabled:
        return None
    config = row.config or {}
    if not (config.get("account_sid") and config.get("auth_token") and config.get("from_number")):
        return None
    return config


async def get_integration(db: Any, user_id: UUID) -> UserIntegration | None:
    return await db.scalar(
        select(UserIntegration).where(UserIntegration.user_id == user_id, UserIntegration.provider == PROVIDER)
    )


def live_blockers(config: dict[str, Any] | None) -> list[str]:
    """Why live mode would refuse to send (shown even in other modes)."""
    if config is None:
        return [LIVE_NEEDS_INTEGRATION]
    if (config.get("from_number") or "").strip() == SANDBOX_SENDER:
        return [LIVE_NEEDS_SENDER]
    return []


def window_state(last_inbound_at: datetime | None, now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    if last_inbound_at is None:
        return {"open": False, "expires_at": None, "seconds_left": 0}
    expires = last_inbound_at + WINDOW
    left = int((expires - now).total_seconds())
    return {"open": left > 0, "expires_at": expires, "seconds_left": max(0, left)}


def _blocked(reason: str, status_code: int = 400) -> WhatsAppError:
    logger.info("[WhatsApp] blocked: %s", reason)
    return WhatsAppError(status_code, reason)


# -------------------------------------------------------------------------------- reads


async def _owned_lead(db: Any, user_id: UUID, lead_id: UUID) -> Lead:
    lead = await db.scalar(select(Lead).where(Lead.id == lead_id, Lead.user_id == user_id))
    if lead is None:
        raise WhatsAppError(404, "Lead not found")
    return lead


async def _contact(db: Any, user_id: UUID, lead_id: UUID, lock: bool = False) -> LeadWhatsApp | None:
    query = select(LeadWhatsApp).where(LeadWhatsApp.user_id == user_id, LeadWhatsApp.lead_id == lead_id)
    return await db.scalar(query.with_for_update() if lock else query)


async def sent_today(db: Any, user_id: UUID) -> int:
    midnight = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    return int(
        await db.scalar(
            select(func.count(Message.id)).where(
                Message.user_id == user_id,
                Message.channel == CHANNEL,
                Message.direction == "outbound",
                Message.sent_at >= midnight,
            )
        )
        or 0
    )


def _blockers(
    current_mode: str,
    config: dict[str, Any] | None,
    contact: LeadWhatsApp | None,
    window: dict[str, Any],
    used: int,
    cap: int,
) -> list[str]:
    """Every reason a send would be refused, in the order send_whatsapp() checks them."""
    reasons: list[str] = []
    if current_mode not in MODES:
        reasons.append("WHATSAPP_MODE must be dry_run, sandbox or live")
    elif current_mode != "dry_run" and config is None:
        reasons.append("Connect Twilio in Settings > Integrations first")
    if contact is None:
        reasons.append("Add the contact's WhatsApp number first")
    else:
        if contact.consent_status == "opted_out":
            reasons.append("This contact opted out of WhatsApp")
        elif contact.consent_status != "opted_in":
            reasons.append("Record the contact's consent before messaging them")
    if not window["open"]:
        reasons.append(WINDOW_CLOSED if contact and contact.last_inbound_at else "Window closed: wait for them to message you")
    if used >= cap:
        reasons.append(f"Daily WhatsApp limit reached ({used} of {cap}). Try again tomorrow (UTC)")
    if current_mode == "sandbox" and contact is not None and contact.phone_e164 not in test_numbers():
        reasons.append("Sandbox mode only sends to numbers listed in WHATSAPP_TEST_NUMBERS")
    if current_mode == "live":
        reasons.extend(live_blockers(config))
    return reasons


def _thread_item(message: Message) -> dict[str, Any]:
    meta = message.meta or {}
    analysis = meta.get("reply_analysis") if isinstance(meta.get("reply_analysis"), dict) else {}
    return {
        "id": str(message.id),
        "direction": message.direction,
        "body": message.body,
        "status": message.status,
        "sent_at": message.sent_at or message.replied_at or message.created_at,
        "delivered_at": message.delivered_at,
        "opened_at": message.opened_at,
        "error": message.send_error,
        "intent": analysis.get("intent"),
        "opt_out": bool(meta.get("opt_out")),
        "suggested_from_ai": bool(meta.get("suggested_from_ai")),
        "mode": meta.get("whatsapp_mode"),
    }


async def thread_messages(db: Any, user_id: UUID, lead_id: UUID, limit: int | None = None) -> list[Message]:
    query = (
        select(Message)
        .where(Message.user_id == user_id, Message.lead_id == lead_id, Message.channel == CHANNEL)
        .order_by(func.coalesce(Message.sent_at, Message.replied_at, Message.created_at).desc(), Message.created_at.desc())
    )
    if limit:
        query = query.limit(limit)
    return list(reversed((await db.scalars(query)).all()))


async def get_state(user_id: UUID, lead_id: UUID) -> dict[str, Any]:
    async with AsyncSessionLocal() as db:
        await _owned_lead(db, user_id, lead_id)
        contact = await _contact(db, user_id, lead_id)
        config = integration_config(await get_integration(db, user_id))
        used = await sent_today(db, user_id)
        thread = await thread_messages(db, user_id, lead_id)
    current_mode = mode()
    cap = daily_cap()
    window = window_state(contact.last_inbound_at if contact else None)
    blockers = _blockers(current_mode, config, contact, window, used, cap)
    return {
        "phone": contact.phone_e164 if contact else None,
        "consent_status": contact.consent_status if contact else "none",
        "consent_source": contact.consent_source if contact else None,
        "consent_note": contact.consent_note if contact else None,
        "consent_at": contact.consent_at if contact else None,
        "opted_out_at": contact.opted_out_at if contact else None,
        "last_inbound_at": contact.last_inbound_at if contact else None,
        "window": window,
        "can_send": not blockers,
        "blockers": blockers,
        "thread": [_thread_item(m) for m in thread],
        "daily": {"used": used, "cap": cap},
        "mode": current_mode,
        "live_blockers": live_blockers(config),
    }


# ------------------------------------------------------------------------------- writes


async def set_contact(user_id: UUID, lead_id: UUID, phone: str) -> None:
    try:
        number = normalize_phone(phone)
    except ValueError as exc:
        raise WhatsAppError(422, str(exc)) from None
    async with AsyncSessionLocal() as db:
        await _owned_lead(db, user_id, lead_id)
        other = await db.scalar(
            select(LeadWhatsApp.lead_id).where(
                LeadWhatsApp.user_id == user_id, LeadWhatsApp.phone_e164 == number, LeadWhatsApp.lead_id != lead_id
            )
        )
        if other is not None:
            raise WhatsAppError(409, "This number already belongs to another lead")
        contact = await _contact(db, user_id, lead_id, lock=True)
        now = datetime.now(UTC)
        if contact is None:
            db.add(LeadWhatsApp(user_id=user_id, lead_id=lead_id, phone_e164=number, consent_status="none", updated_at=now))
        elif contact.phone_e164 != number:
            # A new number is a new person as far as consent and the window go; an opt-out stays.
            contact.phone_e164 = number
            if contact.consent_status != "opted_out":
                contact.consent_status = "none"
                contact.consent_source = None
                contact.consent_note = None
                contact.consent_at = None
            contact.last_inbound_at = None
            contact.updated_at = now
        await db.commit()
    logger.info("[WhatsApp] contact saved lead=%s to=%s", lead_id, mask_phone(number))


async def record_consent(user_id: UUID, lead_id: UUID, source: str, note: str | None) -> None:
    if source not in CONSENT_SOURCES:
        raise WhatsAppError(422, "Choose how the contact gave consent")
    clean = " ".join((note or "").split())[:500] or None
    if source in NOTE_REQUIRED and len(clean or "") < NOTE_MIN:
        raise WhatsAppError(422, f"Add a note of at least {NOTE_MIN} characters saying how they gave consent")
    async with AsyncSessionLocal() as db:
        await _owned_lead(db, user_id, lead_id)
        contact = await _contact(db, user_id, lead_id, lock=True)
        if contact is None:
            raise WhatsAppError(400, "Add the contact's WhatsApp number first")
        if source == "self_test" and mode() == "live":
            raise WhatsAppError(400, "'My own number (test)' is only for dry run and sandbox mode")
        now = datetime.now(UTC)
        contact.consent_status = "opted_in"
        contact.consent_source = source
        contact.consent_note = clean
        contact.consent_at = now
        contact.opted_out_at = None
        contact.updated_at = now
        await db.commit()
    memory_bg("note", user_id, lead_id, f"WhatsApp consent recorded ({source.replace('_', ' ')})", channel=CHANNEL)


async def opt_out(user_id: UUID, lead_id: UUID, manual: bool = True, db: Any = None) -> None:
    """Set opted_out now. With db, runs inside the caller's transaction (no commit)."""
    async def apply(session: Any) -> None:
        contact = await _contact(session, user_id, lead_id, lock=True)
        if contact is None:
            if manual:
                raise WhatsAppError(400, "This lead has no WhatsApp number")
            return
        now = datetime.now(UTC)
        contact.consent_status = "opted_out"
        contact.opted_out_at = now
        contact.updated_at = now

    if db is not None:
        await apply(db)
        return
    async with AsyncSessionLocal() as session:
        await _owned_lead(session, user_id, lead_id)
        await apply(session)
        await session.commit()
    if manual:
        memory_bg("note", user_id, lead_id, "Marked as opted out of WhatsApp", channel=CHANNEL)


async def _log_run(user_id: UUID, lead_id: UUID, status: str, output: dict[str, Any], error: str | None, started: float) -> None:
    try:
        async with AsyncSessionLocal() as db:
            db.add(
                AgentRun(
                    user_id=user_id,
                    lead_id=lead_id,
                    agent_name="outreach_executor",
                    status=status,
                    input={"channel": CHANNEL, "lead_id": str(lead_id)},
                    output=output,
                    error=error,
                    duration_ms=int((perf_counter() - started) * 1000),
                )
            )
            await db.commit()
    except Exception as exc:  # noqa: BLE001
        logger.warning("[WhatsApp] could not log agent run: %s", type(exc).__name__)


async def send_whatsapp(user_id: UUID, lead_id: UUID, text_: str, suggested_from_ai: bool = False) -> dict[str, Any]:
    """Send one free-form message the user wrote (or edited). Every check runs before any Twilio call."""
    started = perf_counter()
    current_mode = mode()
    body = (text_ or "").replace("\x00", "").strip()
    async with AsyncSessionLocal() as db:
        await _owned_lead(db, user_id, lead_id)
        # One sender at a time per user, so the daily cap cannot be raced.
        await db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": f"proscout-whatsapp-{user_id}"})
        config = integration_config(await get_integration(db, user_id))

        # Checked in the documented order; the first failure is returned.
        if current_mode not in MODES:
            raise _blocked("WHATSAPP_MODE must be dry_run, sandbox or live")
        if current_mode != "dry_run" and config is None:
            raise _blocked("Connect Twilio in Settings > Integrations first")
        if not body or len(body) > TEXT_MAX:
            raise _blocked(f"Write a message of 1 to {TEXT_MAX} characters", 422)
        contact = await _contact(db, user_id, lead_id, lock=True)
        if contact is None:
            raise _blocked("Add the contact's WhatsApp number first")
        if contact.consent_status != "opted_in":
            raise _blocked(
                "This contact opted out of WhatsApp" if contact.consent_status == "opted_out"
                else "Record the contact's consent before messaging them",
                403,
            )
        if not window_state(contact.last_inbound_at)["open"]:
            raise _blocked(WINDOW_CLOSED if contact.last_inbound_at else "Window closed: wait for them to message you", 409)
        used = await sent_today(db, user_id)
        cap = daily_cap()
        if used >= cap:
            raise _blocked(f"Daily WhatsApp limit reached ({used} of {cap}). Try again tomorrow (UTC)", 429)
        if current_mode == "sandbox" and contact.phone_e164 not in test_numbers():
            raise _blocked("Sandbox mode only sends to numbers listed in WHATSAPP_TEST_NUMBERS", 403)
        if current_mode == "live":
            problems = live_blockers(config)
            if problems:
                raise _blocked(problems[0], 403)

        phone = contact.phone_e164
        logger.info("[WhatsApp] send lead=%s mode=%s to=%s", lead_id, current_mode, mask_phone(phone))
        if current_mode == "dry_run":
            sid = f"dry_{uuid.uuid4().hex}"
        else:
            try:
                result = await Client(config["account_sid"], config["auth_token"]).send_text(
                    config["from_number"], phone, body, status_callback_url()
                )
            except TwilioError as exc:
                reason = friendly_error(exc.code, exc.message)
                logger.info("[WhatsApp] blocked: twilio code=%s", exc.code)
                await _log_run(user_id, lead_id, "failed", {"mode": current_mode, "daily_used": used, "twilio_code": exc.code}, reason, started)
                raise WhatsAppError(502 if exc.status in (0,) or exc.status >= 500 else 400, reason) from None
            sid = result["sid"]

        lead = await db.scalar(select(Lead).where(Lead.id == lead_id))
        now = datetime.now(UTC)
        message = Message(
            lead_id=lead_id,
            campaign_id=lead.campaign_id if lead else None,
            user_id=user_id,
            channel=CHANNEL,
            direction="outbound",
            body=body,
            status="sent",
            provider_message_id=sid,
            sent_at=now,
            send_mode="live" if current_mode == "live" else "test",
            meta={"whatsapp_mode": current_mode, "suggested_from_ai": bool(suggested_from_ai)},
        )
        db.add(message)
        await db.commit()
        daily_used = used + 1

    memory_bg(
        "message_sent", user_id, lead_id, body, "outbound",
        channel=CHANNEL, source_message_id=message.id, campaign_id=message.campaign_id, occurred_at=now,
    )
    await _log_run(user_id, lead_id, "completed", {"mode": current_mode, "daily_used": daily_used}, None, started)
    return {"message_id": str(message.id), "status": "sent", "mode": current_mode, "daily": {"used": daily_used, "cap": cap}}


async def send_test_message(user_id: UUID) -> dict[str, Any]:
    """Settings 'Send test message': sandbox only, to the first WHATSAPP_TEST_NUMBERS entry. Stores nothing."""
    current_mode = mode()
    if current_mode == "dry_run":
        return {"ok": True, "dry_run": True}
    if current_mode != "sandbox":
        raise WhatsAppError(400, "The test message is only for sandbox mode")
    numbers = test_numbers()
    if not numbers:
        raise WhatsAppError(400, "Add your own number to WHATSAPP_TEST_NUMBERS in .env first")
    async with AsyncSessionLocal() as db:
        config = integration_config(await get_integration(db, user_id))
    if config is None:
        raise WhatsAppError(400, "Connect Twilio first")
    try:
        await Client(config["account_sid"], config["auth_token"]).send_text(
            config["from_number"], numbers[0], "Proscout WhatsApp test", None
        )
    except TwilioError as exc:
        raise WhatsAppError(400, friendly_error(exc.code, exc.message)) from None
    logger.info("[WhatsApp] test message sent to=%s", mask_phone(numbers[0]))
    return {"ok": True, "dry_run": False}
