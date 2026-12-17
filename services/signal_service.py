"""Signal Watcher settings, budget and the approve / dismiss / restore actions.

Approving a signal ONLY creates (or links) a Queued lead through the existing
api.leads.create_lead logic. It never starts research, contact discovery or email.
"""

import logging
import os
import re
from datetime import UTC, datetime, time
from typing import Any
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from database.connection import AsyncSessionLocal
from database.models import Lead, Signal, SignalScan, User

logger = logging.getLogger(__name__)

DOMAIN_RE = re.compile(r"^(?=.{4,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
STATUSES = ("new", "approved", "dismissed")


class SignalError(Exception):
    """An error with an HTTP status and a message that is safe to show the user."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


# ---------------------------------------------------------------- settings


def _env_int(name: str, default: int, low: int, high: int) -> int:
    try:
        value = int(str(os.getenv(name, "")).strip() or default)
    except ValueError:
        return default
    return max(low, min(value, high))


def _env_bool(name: str, default: bool) -> bool:
    raw = (os.getenv(name) or "").strip().lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "on"}


def autoscan_enabled() -> bool:
    return _env_bool("SIGNAL_AUTOSCAN_ENABLED", True)


def scan_interval_hours() -> int:
    return _env_int("SIGNAL_SCAN_INTERVAL_HOURS", 24, 1, 24 * 30)


def tick_minutes() -> int:
    return _env_int("SIGNAL_TICK_MINUTES", 15, 1, 24 * 60)


def max_queries_per_scan() -> int:
    return _env_int("SIGNAL_MAX_QUERIES_PER_SCAN", 4, 1, 10)


def daily_query_cap() -> int:
    return _env_int("SIGNAL_DAILY_QUERY_CAP", 12, 1, 1000)


def min_fit() -> int:
    return _env_int("SIGNAL_MIN_FIT", 45, 0, 100)


def max_age_days() -> int:
    return _env_int("SIGNAL_MAX_AGE_DAYS", 60, 1, 365)


def dev_mode() -> bool:
    # Same default as api/leads.py: unset ENVIRONMENT means development.
    return (os.getenv("ENVIRONMENT") or "development").strip().lower() == "development"


def utc_midnight(now: datetime | None = None) -> datetime:
    now = now or datetime.now(UTC)
    return datetime.combine(now.date(), time.min, tzinfo=UTC)


async def credits_used_today(db: AsyncSession, user_id: UUID) -> int:
    """Tavily searches charged to this user's scans since UTC midnight.
    Running scans hold a reservation for their planned searches."""
    used = await db.scalar(
        select(func.coalesce(func.sum(SignalScan.credits_used), 0)).where(
            SignalScan.user_id == user_id, SignalScan.started_at >= utc_midnight()
        )
    )
    return int(used or 0)


def normalize_domain(value: str | None) -> str | None:
    """'https://www.Acme.com/about' -> 'acme.com'. None when not a valid domain."""
    if not value:
        return None
    domain = str(value).strip().lower()
    domain = re.sub(r"^[a-z][a-z0-9+.-]*://", "", domain)
    domain = domain.split("/")[0].split("?")[0].split("#")[0].split(":")[0].strip(".")
    domain = domain.removeprefix("www.")
    return domain if DOMAIN_RE.match(domain) else None


# ---------------------------------------------------------------- actions


async def _load_signal(db: AsyncSession, user_id: UUID, signal_id: UUID) -> Signal:
    signal = await db.scalar(select(Signal).where(Signal.id == signal_id, Signal.user_id == user_id))
    if signal is None:
        raise SignalError(404, "Signal not found")
    return signal


async def _lead_id_for_domain(db: AsyncSession, user_id: UUID, domain: str) -> UUID | None:
    return await db.scalar(
        select(Lead.id)
        .where(Lead.user_id == user_id, func.lower(Lead.company_domain) == domain)
        .order_by(Lead.created_at)
        .limit(1)
    )


def lead_notes(signal: Signal) -> str:
    return f"Signal ({signal.signal_type}): {signal.trigger_reason}\nSource: {signal.evidence_url or 'unknown'}"


async def approve_signal(user_id: UUID, signal_id: UUID, domain: str | None = None) -> dict[str, Any]:
    """Create a Queued lead from the signal (or link the existing lead with that domain)."""
    # Imported here: api.leads is a router module and imports the agents.
    from api.leads import create_lead
    from schemas.leads import LeadCreate

    async with AsyncSessionLocal() as db:
        signal = await _load_signal(db, user_id, signal_id)
        if signal.status == "approved" and signal.lead_id is not None:
            return {"signal_id": signal.id, "lead_id": signal.lead_id, "created": False}
        if signal.status == "dismissed":
            raise SignalError(409, "Restore this signal before approving it")

        if domain is not None and str(domain).strip():
            clean = normalize_domain(domain)
            if clean is None:
                raise SignalError(400, "Enter a valid domain like acme.com")
        else:
            clean = normalize_domain(signal.company_domain)
        if clean is None:
            raise SignalError(400, "Add the company domain first")

        created = False
        lead_id = await _lead_id_for_domain(db, user_id, clean)
        if lead_id is None:
            user = await db.get(User, user_id)
            if user is None:
                raise SignalError(404, "User not found")
            payload = LeadCreate(
                company_domain=clean,
                company_name=(signal.company_name or "")[:120] or None,
                campaign_id=signal.campaign_id,
                notes=lead_notes(signal),
            )
            try:
                response = await create_lead(payload, user=user, db=db)  # existing logic, commits
                lead_id, created = response.id, True
            except HTTPException as exc:
                if exc.status_code != 409:
                    raise SignalError(exc.status_code, str(exc.detail)) from None
                await db.rollback()
                lead_id = await _lead_id_for_domain(db, user_id, clean)
                if lead_id is None:
                    raise SignalError(409, "This domain is already in your pipeline") from None

        signal = await _load_signal(db, user_id, signal_id)
        if created:
            lead = await db.get(Lead, lead_id)
            if lead is not None:
                lead.signal_type = signal.signal_type
                lead.signal_strength = signal.signal_strength
        signal.company_domain = clean
        signal.status = "approved"
        signal.processed = True
        signal.lead_id = lead_id
        await db.commit()
        logger.info("[Signals] approved signal=%s lead=%s created=%s", signal_id, lead_id, created)
        return {"signal_id": signal_id, "lead_id": lead_id, "created": created}


async def dismiss_signal(user_id: UUID, signal_id: UUID) -> dict[str, Any]:
    async with AsyncSessionLocal() as db:
        signal = await _load_signal(db, user_id, signal_id)
        if signal.status == "approved":
            raise SignalError(409, "This signal is already in your pipeline")
        signal.status = "dismissed"
        signal.processed = True
        await db.commit()
        return {"signal_id": signal_id}


async def restore_signal(user_id: UUID, signal_id: UUID) -> dict[str, Any]:
    async with AsyncSessionLocal() as db:
        signal = await _load_signal(db, user_id, signal_id)
        if signal.status != "dismissed":
            raise SignalError(409, "Only dismissed signals can be restored")
        signal.status = "new"
        signal.processed = False
        await db.commit()
        return {"signal_id": signal_id}
