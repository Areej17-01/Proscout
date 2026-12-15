"""Follow-up scheduler: turns due sequences into follow-up DRAFTS. Never sends.

process_due_sequences(db) is one plain async function so Celery Beat can call it
later; scheduler_loop() runs it in-process every SCHEDULER_INTERVAL_SECONDS.

Concurrency: due rows are claimed with FOR UPDATE SKIP LOCKED and given a short
lease (next_action_at pushed forward) before the slow LLM call, so several
processes can run the loop without drafting the same step twice. If drafting
fails the lease simply expires and the step is retried.

Ticks missed while the server was off are caught up automatically because the
query is "next_action_at <= now()".
"""

import asyncio
import logging
from datetime import UTC, datetime
from time import perf_counter
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from agents.followup_writer import write_followup
from database.connection import AsyncSessionLocal
from database.models import AgentRun, Campaign, EmailSuppression, Lead, OutreachSequence
from services import sequence_service as seq
from services.notifier import notify_bg

logger = logging.getLogger(__name__)

BATCH_SIZE = 20
TERMINAL_LEAD_STATUSES = seq.OUTCOMES  # replied | meeting_booked | lost


def _record(db: AsyncSession, user_id: Any, lead_id: Any, status_value: str, run_input: dict,
            output: dict | None, started: float, error: str | None = None) -> None:
    db.add(AgentRun(
        user_id=user_id, lead_id=lead_id, agent_name="followup_scheduler", status=status_value,
        input=run_input, output=output, error=error,
        duration_ms=int((perf_counter() - started) * 1000),
    ))


async def _stop_reason_for(db: AsyncSession, lead: Lead) -> str | None:
    email = (lead.contact_email or "").strip().lower()
    if email:
        suppressed = await db.scalar(
            select(EmailSuppression.id).where(
                EmailSuppression.user_id == lead.user_id, EmailSuppression.email == email
            )
        )
        if suppressed is not None:
            return "unsubscribed"
    if lead.status in TERMINAL_LEAD_STATUSES:
        return lead.status
    return None


async def _sweep_waiting(db: AsyncSession) -> int:
    """Stop sequences waiting for approval whose lead unsubscribed or closed."""
    rows = (
        await db.execute(
            select(OutreachSequence, Lead)
            .join(Lead, Lead.id == OutreachSequence.lead_id)
            .where(OutreachSequence.status == "awaiting_approval")
            .where(
                or_(
                    Lead.status.in_(TERMINAL_LEAD_STATUSES),
                    select(EmailSuppression.id)
                    .where(
                        EmailSuppression.user_id == Lead.user_id,
                        EmailSuppression.email == func.lower(func.trim(Lead.contact_email)),
                    )
                    .exists(),
                )
            )
            .limit(BATCH_SIZE)
            .with_for_update(of=OutreachSequence, skip_locked=True)
        )
    ).all()
    stopped = 0
    for sequence, lead in rows:
        reason = await _stop_reason_for(db, lead)
        if reason:
            started = perf_counter()
            await seq.stop_sequence(db, sequence, reason)
            _record(db, lead.user_id, lead.id, "completed",
                    {"sequence_id": str(sequence.id), "step": sequence.current_step + 1},
                    {"action": "stopped", "reason": reason}, started)
            stopped += 1
    await db.commit()
    return stopped


async def process_due_sequences(db: AsyncSession) -> dict[str, int]:
    counts = {"drafted": 0, "stopped": 0, "skipped": 0, "failed": 0}
    now = datetime.now(UTC)
    lease_until = now + seq.retry_delay()
    total_steps = len(seq.schedule_days())

    # Due sequences in paused campaigns are counted as skipped but never claimed,
    # so they keep their next_action_at and are drafted as soon as it resumes.
    counts["skipped"] = int(
        await db.scalar(
            select(func.count(OutreachSequence.id))
            .join(Campaign, Campaign.id == OutreachSequence.campaign_id)
            .where(
                OutreachSequence.status == "active",
                OutreachSequence.next_action_at <= now,
                Campaign.status == "paused",
            )
        )
        or 0
    )

    # 1) claim a batch (short transaction)
    claimed = (
        await db.execute(
            select(OutreachSequence)
            .outerjoin(Campaign, Campaign.id == OutreachSequence.campaign_id)
            .where(
                OutreachSequence.status == "active",
                OutreachSequence.next_action_at <= now,
                or_(OutreachSequence.campaign_id.is_(None), Campaign.status.is_(None), Campaign.status != "paused"),
            )
            .order_by(OutreachSequence.next_action_at)
            .limit(BATCH_SIZE)
            .with_for_update(of=OutreachSequence, skip_locked=True)
        )
    ).scalars().all()
    jobs = []
    for sequence in claimed:
        jobs.append((sequence.id, sequence.next_action_at))
        sequence.next_action_at = lease_until
    await db.commit()

    # 2) each sequence in its own transaction
    for sequence_id, original_due in jobs:
        started = perf_counter()
        sequence = await db.scalar(
            select(OutreachSequence).where(OutreachSequence.id == sequence_id).with_for_update()
        )
        if sequence is None or sequence.status != "active":
            await db.commit()
            continue
        lead = await db.get(Lead, sequence.lead_id)
        step = sequence.current_step + 1
        run_input = {"sequence_id": str(sequence.id), "step": step}
        if lead is None:
            await db.commit()
            continue

        reason = await _stop_reason_for(db, lead)
        if reason:
            await seq.stop_sequence(db, sequence, reason)
            _record(db, lead.user_id, lead.id, "completed", run_input, {"action": "stopped", "reason": reason}, started)
            await db.commit()
            counts["stopped"] += 1
            continue

        campaign = await db.get(Campaign, sequence.campaign_id) if sequence.campaign_id else None
        if campaign is not None and campaign.status == "paused":
            sequence.next_action_at = original_due  # paused between claim and now
            _record(db, lead.user_id, lead.id, "completed", run_input, {"action": "skipped", "reason": "campaign_paused"}, started)
            await db.commit()
            counts["skipped"] += 1
            continue

        if step > total_steps:  # schedule shortened since this sequence started
            sequence.status, sequence.stop_reason, sequence.next_action_at = "completed", "finished", None
            await db.commit()
            continue

        user_id, lead_id, company = lead.user_id, lead.id, lead.company_name
        await db.commit()  # release the row before the slow LLM call; the lease protects it

        try:
            await write_followup(lead_id, user_id, sequence_id, step)
        except Exception as exc:
            logger.info("[Scheduler] Draft failed for %s step %s: %s", company, step, exc)
            _record(db, user_id, lead_id, "failed", run_input, {"action": "failed", "reason": str(exc)}, started, str(exc))
            await db.commit()
            counts["failed"] += 1
            continue

        _record(db, user_id, lead_id, "completed", run_input, {"action": "drafted", "reason": f"step {step} due"}, started)
        await db.commit()
        counts["drafted"] += 1
        notify_bg("followup_ready", user_id, {"sequence_id": str(sequence_id), "step": step, "lead_id": str(lead_id)})

    counts["stopped"] += await _sweep_waiting(db)
    return counts


async def scheduler_loop() -> None:
    interval = seq.scheduler_interval_seconds()
    logger.info("[Scheduler] started, every %ss, schedule days %s", interval, seq.schedule_days())
    while True:
        try:
            async with AsyncSessionLocal() as db:
                counts = await process_due_sequences(db)
            line = "[Scheduler] tick: drafted=%s stopped=%s skipped=%s" % (
                counts["drafted"], counts["stopped"], counts["skipped"]
            )
            if counts["failed"]:
                line += " failed=%s" % counts["failed"]
            if any(counts.values()):
                logger.info(line)
            else:
                logger.debug(line)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("[Scheduler] tick failed")
        await asyncio.sleep(interval)
