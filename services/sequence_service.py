"""Follow-up sequence state machine.

A sequence starts when a lead's initial email (step 0) is sent. Each later step
is a follow-up DRAFT written on schedule; the user must approve and send it.
Nothing here sends email.

Sequence status : active | awaiting_approval | completed | stopped
stop_reason     : replied | meeting_booked | lost | unsubscribed | manual | finished
current_step    : the last SENT (or skipped) step. Next step = current_step + 1.
Step k is due at started_at + schedule_days[k-1] days (and never sooner than
FOLLOWUP_MIN_GAP_DAYS after the previous send).

All functions take the caller's session and do NOT commit.
"""

import logging
import os
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from agents.loss_analyzer import analyze_bg
from database.models import Lead, Message, OutreachSequence
from services.notifier import notify_bg
from services.crm_sync import sync_bg
from services.memory_service import OUTCOME_TEXT, memory_bg

logger = logging.getLogger(__name__)

DEFAULT_SCHEDULE_DAYS = (3, 7, 10)
DEFAULT_MIN_GAP_DAYS = 2
DEFAULT_RETRY_MINUTES = 15

OPEN_STATUSES = ("active", "awaiting_approval")
PENDING_MESSAGE_STATUSES = ("draft", "approved")
OUTCOMES = ("replied", "meeting_booked", "lost")
SENT_STATUSES = ("sent", "delivered", "opened", "clicked", "replied", "bounced")


# --------------------------------------------------------------------------- config


def _env_int(name: str, default: int, minimum: int = 0) -> int:
    try:
        return max(int((os.getenv(name) or "").strip()), minimum)
    except ValueError:
        return default


def schedule_days() -> list[int]:
    """FOLLOWUP_SCHEDULE_DAYS, e.g. "3,7,10". Invalid values fall back to the default."""
    raw = (os.getenv("FOLLOWUP_SCHEDULE_DAYS") or "").strip()
    try:
        days = [int(part) for part in raw.split(",") if part.strip()]
    except ValueError:
        days = []
    if not days or any(day <= 0 for day in days) or days != sorted(set(days)):
        if raw:
            logger.warning("[Sequence] Invalid FOLLOWUP_SCHEDULE_DAYS=%r, using default", raw)
        return list(DEFAULT_SCHEDULE_DAYS)
    return days


def min_gap() -> timedelta:
    return timedelta(days=_env_int("FOLLOWUP_MIN_GAP_DAYS", DEFAULT_MIN_GAP_DAYS))


def retry_delay() -> timedelta:
    return timedelta(minutes=_env_int("FOLLOWUP_RETRY_MINUTES", DEFAULT_RETRY_MINUTES, minimum=1))


def scheduler_enabled() -> bool:
    return (os.getenv("SCHEDULER_ENABLED") or "true").strip().lower() in {"1", "true", "yes", "on"}


def scheduler_interval_seconds() -> int:
    return _env_int("SCHEDULER_INTERVAL_SECONDS", 60, minimum=5)


def dev_mode() -> bool:
    # Same default as api/leads.py: unset ENVIRONMENT means development.
    return (os.getenv("ENVIRONMENT") or "development").strip().lower() == "development"


def step_label(step: int, total: int) -> str:
    if step <= 0:
        return "Initial"
    if step >= total:
        return "Final follow-up"
    return f"Follow-up {step}"


def _started(sequence: OutreachSequence) -> datetime:
    return sequence.started_at or sequence.created_at or datetime.now(UTC)


def step_due_at(sequence: OutreachSequence, step: int, days: list[int] | None = None) -> datetime | None:
    days = days or schedule_days()
    if step < 1 or step > len(days):
        return None
    return _started(sequence) + timedelta(days=days[step - 1])


# ---------------------------------------------------------------------- transitions


def _advance(sequence: OutreachSequence, step: int, at: datetime) -> None:
    """Mark `step` as done at `at` and schedule the next one (or finish)."""
    days = schedule_days()
    sequence.current_step = step
    sequence.updated_at = at
    if step < len(days):
        sequence.status = "active"
        sequence.stop_reason = None
        sequence.next_action_at = max(_started(sequence) + timedelta(days=days[step]), at + min_gap())
    else:
        sequence.status = "completed"
        sequence.stop_reason = "finished"
        sequence.next_action_at = None


async def on_message_sent(db: AsyncSession, message: Message) -> OutreachSequence | None:
    """Called by the outreach executor after an email is sent successfully."""
    if message.channel != "email":
        return None
    sent_at = message.sent_at or datetime.now(UTC)
    step = int(message.step or 0)

    if step == 0:
        existing = await db.scalar(
            select(OutreachSequence).where(
                OutreachSequence.lead_id == message.lead_id,
                OutreachSequence.status.in_(OPEN_STATUSES),
            ).limit(1)
        )
        if existing is not None:
            return existing
        days = schedule_days()
        sequence = OutreachSequence(
            lead_id=message.lead_id,
            campaign_id=message.campaign_id,
            current_step=0,
            status="active",
            started_at=sent_at,
            next_action_at=sent_at + timedelta(days=days[0]),
        )
        db.add(sequence)
        await db.flush()
        message.sequence_id = sequence.id
        logger.info("[Sequence] Started for lead %s, first follow-up due %s", message.lead_id, sequence.next_action_at)
        return sequence

    if message.sequence_id is None:
        return None
    sequence = await db.get(OutreachSequence, message.sequence_id, with_for_update=True)
    if sequence is None or sequence.status not in OPEN_STATUSES:
        return sequence
    _advance(sequence, step, sent_at)
    return sequence


async def skip_step(db: AsyncSession, message: Message) -> OutreachSequence:
    """Cancel a follow-up draft and move on exactly as if it had been sent now."""
    if int(message.step or 0) < 1 or message.status not in PENDING_MESSAGE_STATUSES:
        raise ValueError("Only an unsent follow-up draft can be skipped")
    sequence = (
        await db.get(OutreachSequence, message.sequence_id, with_for_update=True)
        if message.sequence_id
        else None
    )
    if sequence is None or sequence.status not in OPEN_STATUSES:
        raise ValueError("This follow-up's sequence is no longer running")
    message.status = "cancelled"
    _advance(sequence, int(message.step), datetime.now(UTC))
    return sequence


async def stop_sequence(db: AsyncSession, sequence: OutreachSequence, reason: str) -> OutreachSequence:
    now = datetime.now(UTC)
    sequence.status = "stopped"
    sequence.stop_reason = reason
    sequence.next_action_at = None
    sequence.updated_at = now
    await db.execute(
        update(Message)
        .where(
            Message.sequence_id == sequence.id,
            Message.step >= 1,
            Message.status.in_(PENDING_MESSAGE_STATUSES),
        )
        .values(status="cancelled")
    )
    lead_name = await db.scalar(select(Lead.company_name).where(Lead.id == sequence.lead_id))
    logger.info("[Sequence] %s stopped: %s", lead_name or sequence.lead_id, reason)
    if reason == "unsubscribed": notify_bg("unsubscribed", None, {"lead_id": str(sequence.lead_id)})
    if reason == "unsubscribed": sync_bg("unsubscribed", None, sequence.lead_id)
    if reason == "unsubscribed": memory_bg("outcome", None, sequence.lead_id, "Contact unsubscribed; sequence stopped")
    if reason == "unsubscribed": analyze_bg(sequence.lead_id, "unsubscribed")
    return sequence


async def open_sequence_for_lead(db: AsyncSession, lead_id: Any) -> OutreachSequence | None:
    return await db.scalar(
        select(OutreachSequence)
        .where(OutreachSequence.lead_id == lead_id, OutreachSequence.status.in_(OPEN_STATUSES))
        .order_by(OutreachSequence.created_at.desc())
        .limit(1)
        .with_for_update()
    )


async def record_outcome(db: AsyncSession, lead: Lead, outcome: str) -> OutreachSequence | None:
    if outcome not in OUTCOMES:
        raise ValueError(f"Outcome must be one of: {', '.join(OUTCOMES)}")
    lead.status = outcome
    lead.updated_at = datetime.now(UTC)
    sequence = await open_sequence_for_lead(db, lead.id)
    if sequence is not None:
        await stop_sequence(db, sequence, outcome)
    notify_bg("outcome", lead.user_id, {"lead_id": str(lead.id), "outcome": outcome, "stopped_sequence": sequence is not None})
    sync_bg("outcome", lead.user_id, lead.id, outcome=outcome)
    memory_bg("outcome", lead.user_id, lead.id, OUTCOME_TEXT[outcome], meta={"outcome": outcome})
    if outcome != "meeting_booked": analyze_bg(lead.id, "not_interested" if outcome == "lost" else "unsubscribed")  # a logged unsubscribe reply arrives as "replied"
    return sequence


# ------------------------------------------------------------------------- timeline


async def latest_sequence_for_lead(db: AsyncSession, lead_id: Any) -> OutreachSequence | None:
    """The open sequence if any, else the most recent finished one."""
    sequence = await db.scalar(
        select(OutreachSequence)
        .where(OutreachSequence.lead_id == lead_id, OutreachSequence.status.in_(OPEN_STATUSES))
        .order_by(OutreachSequence.created_at.desc())
        .limit(1)
    )
    if sequence is None:
        sequence = await db.scalar(
            select(OutreachSequence)
            .where(OutreachSequence.lead_id == lead_id)
            .order_by(OutreachSequence.created_at.desc())
            .limit(1)
        )
    return sequence


async def build_timeline(db: AsyncSession, sequence: OutreachSequence) -> list[dict[str, Any]]:
    days = schedule_days()
    total = len(days)
    now = datetime.now(UTC)
    rows = (
        await db.execute(
            select(Message)
            .where(Message.sequence_id == sequence.id)
            .order_by(Message.created_at.desc())
        )
    ).scalars().all()
    by_step: dict[int, list[Message]] = {}
    for message in rows:
        by_step.setdefault(int(message.step or 0), []).append(message)

    timeline: list[dict[str, Any]] = []
    previous_due: datetime | None = None
    for step in range(0, total + 1):
        messages = by_step.get(step, [])
        sent = next((m for m in messages if m.status in SENT_STATUSES), None)
        pending = next((m for m in messages if m.status in PENDING_MESSAGE_STATUSES), None)
        cancelled = next((m for m in messages if m.status == "cancelled"), None)
        due_at = None if step == 0 else step_due_at(sequence, step, days)
        if step == sequence.current_step + 1 and sequence.next_action_at is not None:
            due_at = sequence.next_action_at
        elif due_at is not None and previous_due is not None:
            due_at = max(due_at, previous_due + min_gap())
        if due_at is not None:
            previous_due = due_at

        if sent is not None:
            state, message = "sent", sent
        elif pending is not None:
            state, message = "draft_ready", pending
        elif cancelled is not None or step <= sequence.current_step:
            state, message = "cancelled", cancelled
        elif sequence.status in ("stopped", "completed"):
            state, message = "cancelled", None
        elif (
            step == sequence.current_step + 1
            and sequence.status == "active"
            and due_at is not None
            and due_at <= now
        ):
            state, message = "due", None
        else:
            state, message = "scheduled", None
        timeline.append(
            {
                "step": step,
                "label": step_label(step, total),
                "state": state,
                "due_at": due_at,
                "sent_at": sent.sent_at if sent is not None else None,
                "message_id": message.id if message is not None else None,
            }
        )
    return timeline
