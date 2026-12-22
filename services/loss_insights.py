"""Loss patterns (Feature 19): plain counting over saved loss reports, never AI.

Also analyze_stale(), which analyzes leads whose sequence finished without a reply.
"""

from __future__ import annotations

import asyncio
import logging
import os
from collections import Counter
from datetime import UTC, datetime, timedelta
from time import monotonic
from typing import Any
from uuid import UUID

from sqlalchemy import exists, func, or_, select
from sqlalchemy.orm import aliased

from agents.loss_analyzer import LossAnalysisError, analyze_loss, remaining_today
from database.connection import AsyncSessionLocal
from database.models import Lead, LossReport, Message, OutreachSequence
from services.sequence_service import OPEN_STATUSES, OUTCOMES

logger = logging.getLogger(__name__)

LOW_SAMPLE = 5
TOP_INDUSTRIES = 5
CAVEAT = (
    "Based on lost deals only. Compare with your overall results before drawing conclusions. "
    "Groups under 5 are anecdotes."
)
TEST_MODE_CAVEAT = "Some emails were sent in test mode to your own inbox, so their opens and clicks are yours."
STALE_PARALLEL = 3
STALE_BUDGET_SECONDS = 90  # no new analysis starts after this, so the request does not hang on a slow model


def stale_days() -> int:
    try:
        return max(0, int((os.getenv("LOSS_STALE_DAYS") or "7").strip()))
    except ValueError:
        return 7


def _breakdown(values: list[Any]) -> list[dict[str, Any]]:
    total = len(values)
    return [
        {"key": key, "count": count, "pct": round(100 * count / total, 1), "low_sample": count < LOW_SAMPLE}
        for key, count in Counter(str(value or "unknown") for value in values).most_common()
    ]


def _average(values: list[Any]) -> float | None:
    numbers = [value for value in values if isinstance(value, (int, float))]
    return round(sum(numbers) / len(numbers), 1) if numbers else None


async def get_loss_insights(
    user_id: UUID, days: int = 90, campaign_id: UUID | None = None, include_sample: bool = False
) -> dict[str, Any]:
    # A failed re-analysis keeps the earlier result, so count every report that has a reason.
    query = select(LossReport.primary_reason, LossReport.stall_stage, LossReport.facts).where(
        LossReport.user_id == user_id,
        LossReport.primary_reason.is_not(None),
        LossReport.analyzed_at >= datetime.now(UTC) - timedelta(days=days),
    )
    if campaign_id:
        query = query.where(LossReport.campaign_id == campaign_id)
    if not include_sample:
        query = query.where(LossReport.sample.is_(False))
    async with AsyncSessionLocal() as db:
        rows = (await db.execute(query)).all()
        samples = await db.scalar(
            select(func.count(LossReport.id)).where(LossReport.user_id == user_id, LossReport.sample.is_(True))
        )
    facts = [row.facts or {} for row in rows]

    def by(key: str) -> list[dict[str, Any]]:
        return _breakdown([f.get(key) for f in facts])

    caveats = [CAVEAT]
    if any(f.get("send_mode") in ("test", "mixed") for f in facts):
        caveats.append(TEST_MODE_CAVEAT)
    return {
        "total": len(rows),
        "low_sample": len(rows) < LOW_SAMPLE,
        "sample_reports": int(samples or 0),
        "by_reason": _breakdown([row.primary_reason for row in rows]),
        "by_stage": _breakdown([row.stall_stage for row in rows]),
        "by_contact_relevance": by("contact_relevance"),
        "by_signal_type": by("signal_type"),
        "by_variant_approach": _breakdown(
            [
                f.get("initial_approach") or (f"variant {f['initial_variant']}" if f.get("initial_variant") else None)
                for f in facts
            ]
        ),
        "by_channel": by("channel"),
        "by_title_bucket": by("contact_title_bucket"),
        "top_industries": by("industry")[:TOP_INDUSTRIES],
        "avg_days_active": _average([f.get("days_active") for f in facts]),
        "avg_followups_sent": _average([f.get("followups_sent") for f in facts]),
        "caveats": caveats,
    }


async def _stale_leads(user_id: UUID) -> list[UUID]:
    """Leads whose sequence finished LOSS_STALE_DAYS ago without a reply and that have no report yet."""
    cutoff = datetime.now(UTC) - timedelta(days=stale_days())
    other = aliased(OutreachSequence)
    async with AsyncSessionLocal() as db:
        return list(
            await db.scalars(
                select(Lead.id)
                .join(OutreachSequence, OutreachSequence.lead_id == Lead.id)
                .where(
                    Lead.user_id == user_id,
                    Lead.status.not_in(OUTCOMES),
                    OutreachSequence.status == "completed",
                    OutreachSequence.stop_reason == "finished",
                    ~exists().where(Message.lead_id == Lead.id, Message.direction == "inbound"),
                    ~exists().where(LossReport.lead_id == Lead.id, LossReport.primary_reason.is_not(None)),
                    # No sequence of this lead is still running or ended too recently.
                    ~exists().where(
                        other.lead_id == Lead.id, or_(other.status.in_(OPEN_STATUSES), other.updated_at > cutoff)
                    ),
                )
                .group_by(Lead.id)
                .order_by(func.max(OutreachSequence.updated_at).desc())
            )
        )


async def analyze_stale(user_id: UUID, limit: int = 10) -> dict[str, Any]:
    """{analyzed, skipped, remaining, limit_reached}. remaining = leads still waiting for an analysis."""
    leads = await _stale_leads(user_id)
    allowed = await remaining_today(user_id)
    batch = leads[: min(limit, allowed)]
    deadline = monotonic() + STALE_BUDGET_SECONDS
    slots = asyncio.Semaphore(STALE_PARALLEL)
    analyzed = skipped = 0
    stop = False

    async def run(lead_id: UUID) -> None:
        nonlocal analyzed, skipped, stop
        async with slots:
            if stop or monotonic() > deadline:
                return
            try:
                await analyze_loss(user_id, lead_id, "no_response", "stale")
                analyzed += 1
            except LossAnalysisError as exc:
                skipped += 1
                stop = stop or exc.status_code == 429  # the provider or the daily cap said no

    await asyncio.gather(*(run(lead_id) for lead_id in batch))
    return {
        "analyzed": analyzed,
        "skipped": skipped,
        "remaining": len(leads) - analyzed,
        "limit_reached": len(leads) - analyzed > 0 and allowed - analyzed < 1,
    }
