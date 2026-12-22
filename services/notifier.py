"""Slack alerts for pipeline events.

Hooks call notify_bg(event, user_id, data) and return immediately; the post
happens in a background task with its own database session. Nothing here may
break or slow the main flow: notify() never raises.

Hooks pass ids, not display text, so each hook stays one line and only ever
sees committed data. notify() resolves names itself.

Privacy: Slack never receives email addresses or message bodies. Subjects,
names, companies and campaigns are allowed; any email address that slips into
free text (for example a provider error) is masked.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import time
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select

from database.connection import AsyncSessionLocal
from database.models import Campaign, Lead, Message, OutreachSequence, UserIntegration
from integrations.slack_client import post_to_slack_detailed
from services.webhooks import emit_notifier_event_bg

logger = logging.getLogger(__name__)

PROVIDER = "slack"
EVENTS = ("email_sent", "followup_ready", "outcome", "unsubscribed", "send_problem")
DEFAULT_EVENTS = {event: True for event in EVENTS}

# The same send problem (e.g. "daily limit reached") is reported at most once per window.
PROBLEM_REPEAT_WINDOW_SECONDS = 15 * 60
_recent_problems: dict[tuple[str, str], float] = {}

# Strong references so background tasks are not garbage collected mid-flight.
_tasks: set[asyncio.Task] = set()

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


# ----------------------------------------------------------------- settings


def events_with_defaults(raw: Any) -> dict[str, bool]:
    events = dict(DEFAULT_EVENTS)
    if isinstance(raw, dict):
        for event in EVENTS:
            if event in raw:
                events[event] = bool(raw[event])
    return events


async def get_slack_integration(db, user_id: Any) -> UserIntegration | None:
    return await db.scalar(
        select(UserIntegration).where(
            UserIntegration.user_id == user_id, UserIntegration.provider == PROVIDER
        )
    )


# ----------------------------------------------------------------- formatting


def _scrub(value: Any) -> str:
    """Plain text, single line, with any email address masked."""
    text = " ".join(str(value or "").split())
    return _EMAIL_RE.sub("[email hidden]", text)


def _mrkdwn(value: Any) -> str:
    return _scrub(value).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _slack_date(when: datetime | None) -> str | None:
    """Slack renders this in each reader's own timezone; the fallback is UTC."""
    if when is None:
        return None
    return f"<!date^{int(when.timestamp())}^{{date_short_pretty}}|{when.strftime('%b %d, %Y')}>"


def _app_link() -> str | None:
    base = (os.getenv("APP_BASE_URL") or "").strip().rstrip("/")
    if not base.startswith(("http://", "https://")):
        return None
    return f"{base}/app/console.html"


def _contact_label(ctx: dict[str, Any]) -> str:
    return ctx.get("contact") or "The contact"


def build_message(event: str, ctx: dict[str, Any]) -> tuple[str, list[dict[str, Any]]]:
    """Return (plain-text fallback, Block Kit blocks) for an event."""
    contact = _contact_label(ctx)
    company = ctx.get("company") or "their company"
    context_bits: list[str] = []

    if event == "email_sent":
        who = contact if not ctx.get("title") else f"{contact} ({ctx['title']})"
        header = f"Email sent to {who} at {company}"
        if ctx.get("subject"):
            context_bits.append(f"Subject: {_mrkdwn(ctx['subject'])}")
        if ctx.get("send_mode") == "test":
            context_bits.append("*TEST MODE*")
        if int(ctx.get("step") or 0) >= 1:
            context_bits.append(f"This was follow-up {ctx['step']}")
        if ctx.get("followup_date"):
            context_bits.append(f"Follow-up 1 scheduled for {ctx['followup_date']}")
    elif event == "followup_ready":
        header = f"Follow-up {ctx.get('step')} of {ctx.get('total')} is ready for your approval"
        if ctx.get("subject"):
            context_bits.append(f"Subject: {_mrkdwn(ctx['subject'])}")
        context_bits.append("Review it under Messages")
    elif event == "outcome":
        outcome = ctx.get("outcome")
        if outcome == "replied":
            header = f"Reply from {contact} at {company}"
        elif outcome == "meeting_booked":
            header = f"Meeting booked with {contact} at {company}"
        else:
            header = f"Lead marked lost: {company}"
        if ctx.get("stopped_sequence"):
            context_bits.append("Follow-up sequence stopped")
    elif event == "unsubscribed":
        header = f"{contact} at {company} unsubscribed. Sequence stopped."
    elif event == "send_problem":
        header = f"Email not sent: {ctx.get('reason') or 'unknown problem'}"
    else:
        header = f"Proscout: {event}"

    header = _scrub(header)[:150]  # Slack header blocks allow 150 characters
    blocks: list[dict[str, Any]] = [
        {"type": "header", "text": {"type": "plain_text", "text": header, "emoji": False}}
    ]

    fields = [
        {"type": "mrkdwn", "text": f"*Contact*\n{_mrkdwn(ctx.get('contact') or '-')}"},
        {"type": "mrkdwn", "text": f"*Company*\n{_mrkdwn(ctx.get('company') or '-')}"},
        {"type": "mrkdwn", "text": f"*Campaign*\n{_mrkdwn(ctx.get('campaign') or 'No campaign')}"},
    ]
    if ctx.get("contact") or ctx.get("company"):
        blocks.append({"type": "section", "fields": fields})

    context_bits.append(f"Proscout · <!date^{int(time.time())}^{{date_short_pretty}} at {{time}}|now>")
    blocks.append({"type": "context", "elements": [{"type": "mrkdwn", "text": " · ".join(context_bits)}]})

    link = _app_link()
    if link:
        blocks.append({
            "type": "actions",
            "elements": [{
                "type": "button",
                "text": {"type": "plain_text", "text": "Open Proscout"},
                "url": link,
                "action_id": "open_proscout",
            }],
        })

    fallback = header
    plain_context = [bit for bit in context_bits[:-1] if bit]
    if plain_context:
        fallback += " | " + " | ".join(re.sub(r"<!date\^\d+\^[^|]*\|([^>]*)>", r"\1", b).replace("*", "")
                                         for b in plain_context)
    return fallback, blocks


# ----------------------------------------------------------------- context lookup


def _uuid(value: Any) -> UUID | None:
    try:
        return UUID(str(value)) if value else None
    except (TypeError, ValueError):
        return None


async def _load_context(db, user_id: UUID, event: str, data: dict[str, Any]) -> dict[str, Any]:
    from services import sequence_service  # lazy: sequence_service imports this module

    ctx: dict[str, Any] = {
        "outcome": data.get("outcome"),
        "reason": _scrub(data.get("reason")) if data.get("reason") else None,
        "stopped_sequence": data.get("stopped_sequence"),
    }

    message = None
    message_id = _uuid(data.get("message_id"))
    if message_id:
        message = await db.scalar(
            select(Message).where(Message.id == message_id, Message.user_id == user_id)
        )

    sequence = None
    sequence_id = _uuid(data.get("sequence_id")) or (message.sequence_id if message else None)
    if sequence_id:
        sequence = await db.scalar(select(OutreachSequence).where(OutreachSequence.id == sequence_id))

    lead_id = _uuid(data.get("lead_id")) or (message.lead_id if message else None) or (
        sequence.lead_id if sequence else None
    )
    lead = None
    if lead_id:
        lead = await db.scalar(select(Lead).where(Lead.id == lead_id, Lead.user_id == user_id))

    if event == "followup_ready" and sequence is not None and message is None:
        step = int(data.get("step") or 0)
        message = await db.scalar(
            select(Message)
            .where(
                Message.sequence_id == sequence.id,
                Message.step == step,
                Message.status.in_(sequence_service.PENDING_MESSAGE_STATUSES),
            )
            .order_by(Message.created_at.desc())
            .limit(1)
        )

    campaign_id = (message.campaign_id if message else None) or (lead.campaign_id if lead else None)
    campaign = None
    if campaign_id:
        campaign = await db.scalar(select(Campaign).where(Campaign.id == campaign_id))

    if lead is not None:
        ctx["contact"] = lead.contact_name
        ctx["title"] = lead.contact_title
        ctx["company"] = lead.company_name
    if campaign is not None:
        ctx["campaign"] = campaign.name
    if message is not None:
        ctx["subject"] = message.subject
        ctx["send_mode"] = message.send_mode
        ctx["step"] = int(message.step or 0)

    if event == "followup_ready":
        ctx["step"] = int(data.get("step") or ctx.get("step") or 0)
        ctx["total"] = len(sequence_service.schedule_days())

    if (
        event == "email_sent"
        and message is not None
        and int(message.step or 0) == 0
        and sequence is not None
        and sequence.status == "active"
        and sequence.next_action_at is not None
    ):
        ctx["followup_date"] = _slack_date(sequence.next_action_at)
    return ctx


# ----------------------------------------------------------------- public API


async def notify(event: str, user_id: Any, data: dict[str, Any] | None = None) -> None:
    """Post one alert if the user has Slack connected and this event turned on. Never raises."""
    try:
        data = data or {}
        if event not in EVENTS:
            logger.info("[Slack] skipped event=%s: unknown event", event)
            return

        async with AsyncSessionLocal() as db:
            user_uuid = _uuid(user_id)
            if user_uuid is None and _uuid(data.get("lead_id")):
                # Some hooks (stop_sequence) only know the lead.
                user_uuid = await db.scalar(select(Lead.user_id).where(Lead.id == _uuid(data["lead_id"])))
            if user_uuid is None:
                logger.info("[Slack] skipped event=%s: unknown user", event)
                return
            row = await get_slack_integration(db, user_uuid)
            if row is None:
                logger.debug("[Slack] skipped event=%s: not connected", event)
                return
            if not row.enabled:
                logger.info("[Slack] skipped event=%s: integration disabled", event)
                return
            config = row.config or {}
            if not events_with_defaults(config.get("events")).get(event, True):
                logger.info("[Slack] skipped event=%s: event turned off", event)
                return
            webhook_url = config.get("webhook_url")
            if not webhook_url:
                logger.info("[Slack] skipped event=%s: no webhook saved", event)
                return

            if event == "send_problem":
                key = (str(user_uuid), _scrub(data.get("reason")))
                last = _recent_problems.get(key)
                now = time.monotonic()
                if last is not None and now - last < PROBLEM_REPEAT_WINDOW_SECONDS:
                    logger.info("[Slack] skipped event=%s: same problem reported recently", event)
                    return
                _recent_problems[key] = now

            ctx = await _load_context(db, user_uuid, event, data)

        text, blocks = build_message(event, ctx)
        ok, error = await post_to_slack_detailed(webhook_url, text, blocks)
        if ok:
            logger.info("[Slack] sent event=%s", event)
        else:
            logger.info("[Slack] failed event=%s: %s", event, error)
    except Exception as exc:
        logger.info("[Slack] failed event=%s: %s", event, type(exc).__name__)


def notify_bg(event: str, user_id: Any, data: dict[str, Any] | None = None) -> None:
    """Fire-and-forget: schedule notify() and return immediately. Never raises."""
    emit_notifier_event_bg(event, user_id, data)  # outbound webhooks, regardless of Slack (Feature 23)
    try:
        task = asyncio.get_running_loop().create_task(notify(event, user_id, data))
        _tasks.add(task)
        task.add_done_callback(_tasks.discard)
    except Exception as exc:
        logger.info("[Slack] skipped event=%s: could not schedule (%s)", event, type(exc).__name__)
