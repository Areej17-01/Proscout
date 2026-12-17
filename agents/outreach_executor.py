"""Outreach Executor: sends ONE approved email message when the user clicks Send.

Safety rails (checked in order, nothing is sent if any fails):
  1. ownership / channel / approved status
  2. lead has a contact email
  3. campaign not paused
  4. contact not suppressed (unsubscribed / bounced / manual)
  5. live mode only: lead not emailed in the last 7 days
  6. daily send limit
  7. provider + mode configuration

Provider-specific code lives in integrations/resend_client.py.
"""

import base64
import hashlib
import hmac
import html
import json
import logging
import os
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from time import perf_counter
from typing import Any
from urllib.parse import quote
from uuid import UUID

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from database.connection import AsyncSessionLocal
from database.models import AgentRun, Campaign, EmailSuppression, Lead, Message
from integrations.resend_client import EmailProviderError, provider_configured, send_via_resend
from services import sequence_service
from services.notifier import notify_bg
from services.crm_sync import sync_bg
from services.memory_service import email_text, memory_bg

logger = logging.getLogger(__name__)

DEFAULT_DAILY_SEND_LIMIT = 30
MAX_DAILY_SEND_LIMIT = 100
RECENT_CONTACT_WINDOW = timedelta(days=7)
EMAIL_PATTERN = re.compile(r"[^@\s<>,;'\"{}]+@[^@\s<>,;'\"{}]+\.[^@\s<>,;'\"{}]+")
TEST_FROM_FALLBACK = "Proscout <onboarding@resend.dev>"

# Statuses that mean "this message went out" (count toward the daily limit).
SENT_STATUSES = ("sent", "delivered", "opened", "clicked", "replied", "bounced")
LEAD_STATUSES_TO_CONTACTED = {"researched", "ready"}
CAMPAIGN_STATUSES_TO_ACTIVE = {"draft", "ready"}


class OutreachError(Exception):
    """A blocked or failed send. Carries the HTTP status the API should return."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


# --------------------------------------------------------------------------- config


@dataclass
class EmailConfig:
    mode: str
    api_key_set: bool
    email_from: str | None
    test_recipient: str | None
    daily_limit: int
    sender_name: str | None
    physical_address: str | None
    reply_to: str | None
    app_base_url: str | None
    unsubscribe_secret: str | None
    live_blockers: list[str] = field(default_factory=list)


def _env(name: str) -> str | None:
    value = (os.getenv(name) or "").strip()
    return value or None


def _daily_limit() -> int:
    raw = _env("DAILY_SEND_LIMIT")
    try:
        value = int(raw) if raw is not None else DEFAULT_DAILY_SEND_LIMIT
    except ValueError:
        value = DEFAULT_DAILY_SEND_LIMIT
    return min(max(value, 0), MAX_DAILY_SEND_LIMIT)


def _email_address(value: str | None) -> str:
    """Extract the bare address from 'Name <addr@x.com>' or 'addr@x.com'."""
    if not value:
        return ""
    match = re.search(r"<([^>]+)>", value)
    return (match.group(1) if match else value).strip().lower()


def load_email_config() -> EmailConfig:
    mode = "live" if (_env("EMAIL_MODE") or "test").lower() == "live" else "test"
    config = EmailConfig(
        mode=mode,
        api_key_set=provider_configured(),
        email_from=_env("EMAIL_FROM"),
        test_recipient=_env("TEST_EMAIL_RECIPIENT"),
        daily_limit=_daily_limit(),
        sender_name=_env("SENDER_NAME"),
        physical_address=_env("PHYSICAL_ADDRESS"),
        reply_to=_env("REPLY_TO_EMAIL"),
        app_base_url=(_env("APP_BASE_URL") or "").rstrip("/") or None,
        unsubscribe_secret=_env("UNSUBSCRIBE_SECRET"),
    )
    blockers: list[str] = []
    if not config.email_from:
        blockers.append("EMAIL_FROM is not set")
    elif _email_address(config.email_from).endswith("@resend.dev"):
        blockers.append("EMAIL_FROM must be on your own verified domain, not @resend.dev")
    if not config.physical_address:
        blockers.append("PHYSICAL_ADDRESS is not set")
    if not config.app_base_url:
        blockers.append("APP_BASE_URL is not set (needed for unsubscribe links)")
    if not config.unsubscribe_secret:
        blockers.append("UNSUBSCRIBE_SECRET is not set")
    config.live_blockers = blockers
    return config


def effective_from(config: EmailConfig) -> str | None:
    if config.email_from:
        return config.email_from
    return TEST_FROM_FALLBACK if config.mode == "test" else None


def mask_email(value: str | None) -> str | None:
    if not value or "@" not in value:
        return value
    local, domain = value.split("@", 1)
    return f"{local[:1]}***@{domain}"


# ---------------------------------------------------------------------- unsubscribe


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64url_decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def _signature(secret: str, payload: str) -> str:
    digest = hmac.new(secret.encode("utf-8"), payload.encode("ascii"), hashlib.sha256).digest()
    return _b64url_encode(digest)


def make_unsubscribe_token(user_id: UUID | str, email: str, secret: str) -> str:
    body = json.dumps({"uid": str(user_id), "email": email.strip().lower()}, separators=(",", ":"))
    payload = _b64url_encode(body.encode("utf-8"))
    return f"{payload}.{_signature(secret, payload)}"


def verify_unsubscribe_token(token: str | None) -> dict[str, str] | None:
    """Return {"uid", "email"} for a valid token, else None. Tokens do not expire."""
    secret = _env("UNSUBSCRIBE_SECRET")
    if not secret or not token or token.count(".") != 1:
        return None
    payload, signature = token.split(".", 1)
    try:
        if not hmac.compare_digest(_signature(secret, payload), signature):
            return None
        data = json.loads(_b64url_decode(payload))
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    uid, email = data.get("uid"), data.get("email")
    if not isinstance(uid, str) or not isinstance(email, str) or "@" not in email:
        return None
    try:
        UUID(uid)
    except ValueError:
        return None
    return {"uid": uid, "email": email.strip().lower()}


def unsubscribe_url(config: EmailConfig, user_id: UUID, email: str) -> str:
    token = make_unsubscribe_token(user_id, email, config.unsubscribe_secret or "")
    return f"{config.app_base_url}/unsubscribe?t={quote(token, safe='')}"


# ------------------------------------------------------------------------ email body


def build_email(
    config: EmailConfig,
    subject: str,
    body: str,
    lead_email: str,
    unsub_url: str,
) -> dict[str, str]:
    """Return {"subject", "text", "html"} with footer (and test banner in test mode)."""
    body = (body or "").replace("\r\n", "\n").strip()
    address = config.physical_address or (
        "[set PHYSICAL_ADDRESS in .env]" if config.mode == "test" else ""
    )
    footer_lines = [line for line in (config.sender_name, address) if line]
    unsub_line = f"Don't want these emails? Unsubscribe: {unsub_url}"

    text_parts: list[str] = []
    if config.mode == "test":
        subject = f"[TEST -> {lead_email}] {subject}"
        text_parts.append(f"TEST MODE: in live mode this would go to {lead_email}\n")
    text_parts.append(body)
    text_parts.append("\n--\n" + "\n".join([*footer_lines, unsub_line]))
    text_body = "\n".join(text_parts)

    paragraphs = [p for p in re.split(r"\n\s*\n", body) if p.strip()]
    body_html = "".join(
        f'<p style="margin:0 0 14px;">{html.escape(p.strip()).replace(chr(10), "<br>")}</p>'
        for p in paragraphs
    )
    footer_html = "<br>".join(html.escape(line) for line in footer_lines)
    safe_url = html.escape(unsub_url, quote=True)
    banner_html = ""
    if config.mode == "test":
        banner_html = (
            '<div style="margin:0 0 18px;padding:10px 12px;background:#fff4d6;border:1px solid #f2c94c;'
            'border-radius:6px;color:#5c4400;font-size:13px;font-weight:600;">'
            f"TEST MODE: in live mode this would go to {html.escape(lead_email)}</div>"
        )
    html_body = (
        '<!DOCTYPE html><html><body style="margin:0;padding:0;background:#ffffff;">'
        '<div style="max-width:600px;padding:20px;font-family:-apple-system,BlinkMacSystemFont,'
        "'Segoe UI',Roboto,Helvetica,Arial,sans-serif;font-size:15px;line-height:1.55;color:#111418;\">"
        f"{banner_html}{body_html}"
        '<hr style="border:none;border-top:1px solid #e3e7eb;margin:24px 0 12px;">'
        '<div style="font-size:12px;line-height:1.5;color:#8a949e;">'
        f"{footer_html}{'<br>' if footer_html else ''}"
        f'Don\'t want these emails? Unsubscribe: <a href="{safe_url}" style="color:#8a949e;">{safe_url}</a>'
        "</div></div></body></html>"
    )
    return {"subject": subject, "text": text_body, "html": html_body}


# ---------------------------------------------------------------------------- counts


def _utc_day_start(now: datetime) -> datetime:
    return now.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)


async def count_sent_today(db: AsyncSession, user_id: UUID) -> int:
    now = datetime.now(UTC)
    count = await db.scalar(
        select(func.count(Message.id)).where(
            Message.user_id == user_id,
            Message.channel == "email",
            Message.status.in_(SENT_STATUSES),
            Message.sent_at >= _utc_day_start(now),
        )
    )
    return int(count or 0)


async def email_status(db: AsyncSession, user_id: UUID) -> dict[str, Any]:
    config = load_email_config()
    sent_today = await count_sent_today(db, user_id)
    return {
        "configured": config.api_key_set,
        "mode": config.mode,
        "from": effective_from(config),
        "test_recipient": mask_email(config.test_recipient),
        "daily_limit": config.daily_limit,
        "sent_today": sent_today,
        "remaining": max(config.daily_limit - sent_today, 0),
        "live_ready": not config.live_blockers,
        "live_blockers": config.live_blockers,
    }


# ------------------------------------------------------------------------------ send


def _block(reason: str, status_code: int) -> OutreachError:
    logger.info("[Outreach] Blocked: %s", reason)
    return OutreachError(status_code, reason)


async def _record_run(
    db: AsyncSession,
    user_id: UUID,
    lead_id: UUID | None,
    status_value: str,
    started_at: float,
    input_payload: dict[str, Any],
    output_payload: dict[str, Any] | None = None,
    error: str | None = None,
) -> None:
    db.add(
        AgentRun(
            user_id=user_id,
            lead_id=lead_id,
            agent_name="outreach_executor",
            status=status_value,
            input=input_payload,
            output=output_payload,
            error=error,
            tokens_used=None,
            duration_ms=int((perf_counter() - started_at) * 1000),
        )
    )


async def send_email_message(message_id: UUID | str, user_id: UUID | str) -> dict[str, Any]:
    started_at = perf_counter()
    message_uuid = UUID(str(message_id))
    user_uuid = UUID(str(user_id))
    config = load_email_config()

    async with AsyncSessionLocal() as db:
        try:
            # Serialize sends per user so the daily-limit count cannot race,
            # then lock the message row for the whole call (double-click safe).
            await db.execute(
                text("SELECT pg_advisory_xact_lock(hashtext(:key))"),
                {"key": f"proscout-send-{user_uuid}"},
            )
            message = await db.scalar(
                select(Message)
                .where(Message.id == message_uuid, Message.user_id == user_uuid)
                .with_for_update()
            )

            # 1. ownership / channel / status
            if message is None:
                raise _block("Message not found", 404)
            if message.channel != "email":
                raise _block("Only email is supported right now", 400)
            if message.status in SENT_STATUSES:
                raise _block("Already sent", 409)
            if message.status != "approved":
                raise _block("Approve this variant first", 409)

            lead = await db.scalar(
                select(Lead).where(Lead.id == message.lead_id, Lead.user_id == user_uuid)
            )
            if lead is None:
                raise _block("Lead not found", 404)

            # 2. contact email
            lead_email = (lead.contact_email or "").strip().lower()
            if not lead_email:
                raise _block("This lead has no contact email", 400)
            if not EMAIL_PATTERN.fullmatch(lead_email):
                raise _block("This lead's contact email is not a valid address", 400)

            # 3. campaign paused
            campaign = None
            if message.campaign_id is not None:
                campaign = await db.scalar(
                    select(Campaign).where(
                        Campaign.id == message.campaign_id, Campaign.user_id == user_uuid
                    )
                )
            if campaign is not None and campaign.status == "paused":
                raise _block("Campaign is paused", 409)

            # 4. suppression
            suppressed = await db.scalar(
                select(EmailSuppression.id).where(
                    EmailSuppression.user_id == user_uuid,
                    EmailSuppression.email == lead_email,
                )
            )
            if suppressed is not None:
                raise _block("This contact has unsubscribed", 409)

            # 5. live only: recently emailed (follow-ups, step >= 1, are expected)
            if config.mode == "live" and int(message.step or 0) == 0:
                recent = await db.scalar(
                    select(Message.id).where(
                        Message.user_id == user_uuid,
                        Message.lead_id == lead.id,
                        Message.channel == "email",
                        Message.sent_at.is_not(None),
                        Message.sent_at >= datetime.now(UTC) - RECENT_CONTACT_WINDOW,
                    ).limit(1)
                )
                if recent is not None:
                    raise _block("Already emailed this lead in the last 7 days", 409)

            # 6. daily limit
            sent_today = await count_sent_today(db, user_uuid)
            if sent_today >= config.daily_limit:
                notify_bg("send_problem", user_uuid, {"reason": f"Daily limit reached ({sent_today} of {config.daily_limit})", "message_id": str(message.id)})
                raise _block(
                    f"Daily limit reached ({sent_today} of {config.daily_limit})", 429
                )

            # 7. configuration
            if not config.api_key_set:
                raise _block("Email provider not configured", 400)
            if not config.unsubscribe_secret:
                raise _block("UNSUBSCRIBE_SECRET is not set in .env", 400)
            if config.mode == "test":
                if not config.test_recipient:
                    raise _block("Test mode needs TEST_EMAIL_RECIPIENT in .env", 400)
                if not config.app_base_url:
                    raise _block("APP_BASE_URL is not set in .env", 400)
            elif config.live_blockers:
                raise _block(
                    "Live mode is not ready: " + "; ".join(config.live_blockers), 400
                )

            recipient = config.test_recipient if config.mode == "test" else lead_email
            from_address = effective_from(config) or ""
            unsub = unsubscribe_url(config, user_uuid, lead_email)
            email = build_email(config, message.subject or "", message.body or "", lead_email, unsub)
            run_input = {"message_id": str(message.id), "mode": config.mode}

            logger.info("[Outreach] Sending message %s mode=%s", message.id, config.mode)
            try:
                result = await send_via_resend(
                    from_=from_address,
                    to=recipient or "",
                    subject=email["subject"],
                    text=email["text"],
                    html=email["html"],
                    headers={
                        "List-Unsubscribe": f"<{unsub}>",
                        "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
                    },
                    reply_to=config.reply_to,
                    idempotency_key=f"proscout-msg-{message.id}",
                )
            except EmailProviderError as exc:
                message.send_error = exc.message
                await _record_run(
                    db, user_uuid, lead.id, "failed", started_at, run_input, error=exc.message
                )
                logger.info("[Outreach] Blocked: provider error %s %s", exc.status_code, exc.message)
                # Commit the error + failed run; message stays "approved".
                await db.commit()
                notify_bg("send_problem", user_uuid, {"reason": f"provider error: {exc.message}", "message_id": str(message.id)})
                if exc.status_code == 429:
                    raise OutreachError(429, "Email provider rate limit, try again shortly") from exc
                raise OutreachError(502, exc.message) from exc

            now = datetime.now(UTC)
            message.status = "sent"
            message.sent_at = now
            message.provider_message_id = result["id"]
            message.sent_to = recipient
            message.send_mode = config.mode
            message.send_error = None

            if lead.status in LEAD_STATUSES_TO_CONTACTED:
                lead.status = "outreach_sent"
                lead.updated_at = now
            if campaign is not None and campaign.status in CAMPAIGN_STATUSES_TO_ACTIVE:
                campaign.status = "active"
                campaign.updated_at = now

            sent_today += 1
            output = {
                "sent_to": recipient,
                "provider_message_id": result["id"],
                "mode": config.mode,
                "sent_today": sent_today,
                "daily_limit": config.daily_limit,
            }
            await _record_run(db, user_uuid, lead.id, "completed", started_at, run_input, output)
            # The email is already out: a sequence error must never undo the send record.
            try:
                async with db.begin_nested():
                    await sequence_service.on_message_sent(db, message)
            except Exception:
                logger.exception("[Outreach] Sequence update failed for message %s", message.id)
            logger.info(
                "[Outreach] Sent -> %s (%s) %s/%s today",
                recipient,
                result["id"],
                sent_today,
                config.daily_limit,
            )
            await db.commit()
            notify_bg("email_sent", user_uuid, {"message_id": str(message.id)})
            sync_bg("email_sent", user_uuid, lead.id, message_id=message.id)
            memory_bg("email_sent", user_uuid, lead.id, email_text(message.subject, message.body), "outbound", occurred_at=message.sent_at, source_message_id=message.id, campaign_id=message.campaign_id, channel=message.channel, step=int(message.step or 0))
        except OutreachError:
            if db.in_transaction():
                await db.rollback()
            raise
        except Exception:
            if db.in_transaction():
                await db.rollback()
            raise

        return {
            "status": "sent",
            "mode": config.mode,
            "sent_to": recipient,
            "provider_message_id": result["id"],
            "sent_today": sent_today,
            "daily_limit": config.daily_limit,
            "message": message,
        }
