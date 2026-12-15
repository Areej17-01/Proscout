"""Signal Watcher auto-scan: once per SIGNAL_SCAN_INTERVAL_HOURS per opted-in campaign.

process_due_scans(db) is a plain async function so Celery Beat can call it later;
signal_scheduler_loop() runs it in-process every SIGNAL_TICK_MINUTES.
Scans run one at a time and stop for a user once their daily search cap is hit.
"""

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from agents.signal_watcher import run_scan
from database.connection import AsyncSessionLocal
from database.models import Campaign, CampaignSignalSettings
from integrations.tavily_client import tavily_configured
from services import signal_service as settings
from services.signal_service import SignalError, credits_used_today

logger = logging.getLogger(__name__)

BATCH_SIZE = 20
STARTUP_DELAY_SECONDS = 30


async def process_due_scans(db: AsyncSession) -> dict[str, Any]:
    """Run due auto-scans. Never raises."""
    summary = {"due": 0, "scanned": 0, "created": 0, "skipped_budget": 0, "failed": 0}
    try:
        if not tavily_configured():
            return summary
        cutoff = datetime.now(UTC) - timedelta(hours=settings.scan_interval_hours())
        rows = (
            await db.execute(
                select(Campaign.id, Campaign.user_id)
                .join(CampaignSignalSettings, CampaignSignalSettings.campaign_id == Campaign.id)
                .where(
                    CampaignSignalSettings.auto_scan.is_(True),
                    or_(CampaignSignalSettings.last_scan_at.is_(None), CampaignSignalSettings.last_scan_at < cutoff),
                    Campaign.status != "paused",
                    func.length(func.trim(func.coalesce(Campaign.icp_description, ""))) > 0,
                )
                .order_by(CampaignSignalSettings.last_scan_at.asc().nulls_first())
                .limit(BATCH_SIZE)
            )
        ).all()
        await db.rollback()  # end the read transaction before the slow scans
        summary["due"] = len(rows)
        capped: set[Any] = set()
        for campaign_id, user_id in rows:
            if user_id in capped:
                summary["skipped_budget"] += 1
                continue
            used = await credits_used_today(db, user_id)
            await db.rollback()
            if used + settings.max_queries_per_scan() > settings.daily_query_cap():
                capped.add(user_id)
                summary["skipped_budget"] += 1
                continue
            try:
                result = await run_scan(user_id, campaign_id, "auto")
                summary["scanned"] += 1
                summary["created"] += result["created"]
            except SignalError as exc:
                if exc.status == 429:
                    capped.add(user_id)
                    summary["skipped_budget"] += 1
                elif exc.status != 409:  # 409: a manual scan is running right now
                    summary["failed"] += 1
            except Exception:  # noqa: BLE001
                logger.exception("[Signals] auto-scan crashed for campaign %s", campaign_id)
                summary["failed"] += 1
    except Exception:  # noqa: BLE001 - the loop must keep running
        logger.exception("[Signals] process_due_scans failed")
    return summary


async def signal_scheduler_loop() -> None:
    logger.info("[Signals] auto-scan loop started, tick every %s min", settings.tick_minutes())
    await asyncio.sleep(STARTUP_DELAY_SECONDS)
    while True:
        if settings.autoscan_enabled():
            try:
                async with AsyncSessionLocal() as db:
                    summary = await process_due_scans(db)
                if summary["due"]:
                    logger.info("[Signals] auto-scan tick %s", summary)
            except Exception:  # noqa: BLE001
                logger.exception("[Signals] auto-scan tick failed")
        await asyncio.sleep(settings.tick_minutes() * 60)
