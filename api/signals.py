"""Signals API: scan a campaign, list / approve / dismiss / restore signals, auto-scan settings, budget."""

import logging
from datetime import UTC, date, datetime, timedelta
from typing import Annotated
from urllib.parse import urlparse
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from agents.signal_watcher import run_scan
from api.leads import get_current_user
from database.connection import get_db
from database.models import Campaign, CampaignSignalSettings, Signal, SignalScan, User
from integrations.tavily_client import tavily_configured
from schemas.signals import (
    ApproveRequest,
    ApproveResponse,
    BudgetResponse,
    LastScan,
    SampleResponse,
    ScanResponse,
    SignalCounts,
    SignalItem,
    SignalListResponse,
    SignalSettingsResponse,
    SignalSettingsUpdate,
    as_points,
)
from services import signal_service as svc
from services.signal_service import SignalError

logger = logging.getLogger(__name__)

campaign_signals_router = APIRouter(prefix="/api/v1/campaigns", tags=["signals"])
signals_router = APIRouter(prefix="/api/v1/signals", tags=["signals"])
dev_signals_router = APIRouter(prefix="/api/v1/dev/signals", tags=["signals"])


def http_error(exc: SignalError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=exc.message)


def evidence_host(url: str | None) -> str | None:
    if not url:
        return None
    host = (urlparse(url).hostname or "").lower()
    return host.removeprefix("www.") or None


def to_item(signal: Signal, campaign_name: str | None) -> SignalItem:
    raw = signal.raw_data if isinstance(signal.raw_data, dict) else {}
    return SignalItem(
        id=signal.id,
        company_name=signal.company_name,
        company_domain=signal.company_domain,
        signal_type=signal.signal_type,
        signal_strength=signal.signal_strength,
        trigger_reason=signal.trigger_reason,
        fit_score=signal.fit_score,
        fit_reason=signal.fit_reason,
        evidence_url=signal.evidence_url,
        evidence_host=evidence_host(signal.evidence_url),
        evidence_quote=signal.evidence_quote,
        event_date=signal.event_date,
        matched_icp_points=as_points(raw),
        campaign_id=signal.campaign_id,
        campaign_name=campaign_name,
        status=signal.status,
        lead_id=signal.lead_id,
        detected_at=signal.detected_at,
        sample=bool(raw.get("sample")),
    )


def item_select():
    return select(Signal, Campaign.name).outerjoin(Campaign, Campaign.id == Signal.campaign_id)


async def load_item(db: AsyncSession, user_id: UUID, signal_id: UUID) -> SignalItem:
    row = (await db.execute(item_select().where(Signal.id == signal_id, Signal.user_id == user_id))).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Signal not found")
    return to_item(*row)


async def owned_campaign(db: AsyncSession, user_id: UUID, campaign_id: UUID) -> Campaign:
    campaign = await db.scalar(select(Campaign).where(Campaign.id == campaign_id, Campaign.user_id == user_id))
    if campaign is None:
        raise HTTPException(status_code=404, detail="Campaign not found")
    return campaign


# ------------------------------------------------------------------ scan + settings


@campaign_signals_router.post("/{campaign_id}/signals/scan", response_model=ScanResponse)
async def scan_campaign(
    campaign_id: UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> ScanResponse:
    user_id = user.id
    await db.rollback()  # do not hold a DB connection open during the 10-40 second scan
    try:
        return ScanResponse(**await run_scan(user_id, campaign_id, "manual"))
    except SignalError as exc:
        raise http_error(exc) from None


async def settings_response(db: AsyncSession, campaign_id: UUID) -> SignalSettingsResponse:
    settings_row = await db.get(CampaignSignalSettings, campaign_id)
    scan = await db.scalar(
        select(SignalScan).where(SignalScan.campaign_id == campaign_id).order_by(SignalScan.started_at.desc()).limit(1)
    )
    last_scan = None
    if scan is not None:
        last_scan = LastScan(
            status=scan.status, created=scan.created_count, credits_used=scan.credits_used or 0,
            finished_at=scan.finished_at, error=scan.error,
        )
    return SignalSettingsResponse(
        auto_scan=bool(settings_row and settings_row.auto_scan),
        last_scan_at=settings_row.last_scan_at if settings_row else None,
        last_scan=last_scan,
    )


@campaign_signals_router.get("/{campaign_id}/signal-settings", response_model=SignalSettingsResponse)
async def get_signal_settings(
    campaign_id: UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> SignalSettingsResponse:
    await owned_campaign(db, user.id, campaign_id)
    return await settings_response(db, campaign_id)


@campaign_signals_router.put("/{campaign_id}/signal-settings", response_model=SignalSettingsResponse)
async def put_signal_settings(
    campaign_id: UUID,
    payload: SignalSettingsUpdate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> SignalSettingsResponse:
    await owned_campaign(db, user.id, campaign_id)
    row = await db.get(CampaignSignalSettings, campaign_id)
    if row is None:
        row = CampaignSignalSettings(campaign_id=campaign_id)
        db.add(row)
    row.auto_scan = payload.auto_scan
    row.updated_at = datetime.now(UTC)
    await db.commit()
    return await settings_response(db, campaign_id)


# ------------------------------------------------------------------ list + actions


@signals_router.get("/budget", response_model=BudgetResponse)
async def get_budget(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> BudgetResponse:
    return BudgetResponse(
        used_today=await svc.credits_used_today(db, user.id),
        daily_cap=svc.daily_query_cap(),
        max_per_scan=svc.max_queries_per_scan(),
        tavily_configured=tavily_configured(),
        autoscan_enabled=svc.autoscan_enabled(),
        interval_hours=svc.scan_interval_hours(),
        dev_mode=svc.dev_mode(),
    )


@signals_router.get("", response_model=SignalListResponse)
async def list_signals(
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    campaign_id: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> SignalListResponse:
    if status_filter and status_filter not in svc.STATUSES:
        raise HTTPException(status_code=400, detail="status must be new, approved or dismissed")
    base = [Signal.user_id == user.id]
    if campaign_id is not None:
        base.append(Signal.campaign_id == campaign_id)

    counts = SignalCounts()
    for status_value, count in (
        await db.execute(select(Signal.status, func.count()).where(*base).group_by(Signal.status))
    ).all():
        if status_value in svc.STATUSES:
            setattr(counts, status_value, count)

    conditions = base + ([Signal.status == status_filter] if status_filter else [])
    total = await db.scalar(select(func.count()).select_from(Signal).where(*conditions))
    rows = (
        await db.execute(
            item_select()
            .where(*conditions)
            .order_by(Signal.detected_at.desc(), Signal.fit_score.desc().nulls_last())
            .limit(limit)
            .offset(offset)
        )
    ).all()
    return SignalListResponse(items=[to_item(*row) for row in rows], total=total or 0, counts=counts)


@signals_router.post("/{signal_id}/approve", response_model=ApproveResponse)
async def approve(
    signal_id: UUID,
    payload: ApproveRequest | None = None,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ApproveResponse:
    try:
        result = await svc.approve_signal(user.id, signal_id, payload.domain if payload else None)
    except SignalError as exc:
        raise http_error(exc) from None
    return ApproveResponse(
        signal=await load_item(db, user.id, signal_id), lead_id=result["lead_id"], created=result["created"]
    )


@signals_router.post("/{signal_id}/dismiss", response_model=SignalItem)
async def dismiss(
    signal_id: UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> SignalItem:
    try:
        await svc.dismiss_signal(user.id, signal_id)
    except SignalError as exc:
        raise http_error(exc) from None
    return await load_item(db, user.id, signal_id)


@signals_router.post("/{signal_id}/restore", response_model=SignalItem)
async def restore(
    signal_id: UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> SignalItem:
    try:
        await svc.restore_signal(user.id, signal_id)
    except SignalError as exc:
        raise http_error(exc) from None
    return await load_item(db, user.id, signal_id)


# ------------------------------------------------------------------ dev only

SAMPLES = (
    {
        "company_name": "Northwind Analytics (sample)",
        "company_domain": "northwind-analytics.example",
        "signal_type": "funding",
        "signal_strength": "high",
        "trigger_reason": "Raised a $12M Series A to expand its sales team (sample data)",
        "fit_score": 84,
        "fit_reason": "B2B SaaS, 40 employees, selling to mid-market finance teams (sample data)",
        "evidence_quote": "Northwind Analytics today announced a $12 million Series A round to grow its go-to-market team.",
        "days_ago": 3,
        "points": ["B2B SaaS", "Series A stage", "Building a sales team"],
    },
    {
        "company_name": "Bluefin Logistics (sample)",
        "company_domain": None,
        "signal_type": "hiring",
        "signal_strength": "medium",
        "trigger_reason": "Hiring a Head of Sales for its North America expansion (sample data)",
        "fit_score": 66,
        "fit_reason": "Logistics software company growing a first sales team (sample data)",
        "evidence_quote": "We are looking for a Head of Sales to build and lead our North America team.",
        "days_ago": None,
        "points": ["First sales leader", "North America"],
    },
    {
        "company_name": "Larkspur Health (sample)",
        "company_domain": "larkspur-health.example",
        "signal_type": "news",
        "signal_strength": "low",
        "trigger_reason": "Launched a new patient-intake product in the UK (sample data)",
        "fit_score": 48,
        "fit_reason": "Health tech, adjacent to the ICP but outside the core region (sample data)",
        "evidence_quote": "Larkspur Health has launched its patient-intake platform for clinics across the UK.",
        "days_ago": 19,
        "points": ["Product launch"],
    },
)


@dev_signals_router.post("/sample", response_model=SampleResponse)
async def add_sample_signals(
    campaign_id: UUID | None = None,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> SampleResponse:
    if not svc.dev_mode():
        raise HTTPException(status_code=404, detail="Not found")
    if campaign_id is not None:
        await owned_campaign(db, user.id, campaign_id)
    existing = set(
        (
            await db.execute(
                select(func.lower(Signal.company_name)).where(
                    Signal.user_id == user.id, func.lower(Signal.company_name).in_([s["company_name"].lower() for s in SAMPLES])
                )
            )
        ).scalars().all()
    )
    today = date.today()
    created = []
    for index, sample in enumerate(SAMPLES, start=1):
        if sample["company_name"].lower() in existing:
            continue
        signal = Signal(
            user_id=user.id, campaign_id=campaign_id, status="new", processed=False,
            company_name=sample["company_name"], company_domain=sample["company_domain"],
            signal_type=sample["signal_type"], signal_strength=sample["signal_strength"],
            trigger_reason=sample["trigger_reason"], fit_score=sample["fit_score"], fit_reason=sample["fit_reason"],
            evidence_url=f"https://example.com/sample-signal-{index}", evidence_quote=sample["evidence_quote"],
            event_date=(today - timedelta(days=sample["days_ago"])) if sample["days_ago"] is not None else None,
            raw_data={"sample": True, "matched_icp_points": sample["points"], "query_type": sample["signal_type"]},
        )
        db.add(signal)
        created.append(signal)
    await db.flush()
    ids = [s.id for s in created]
    await db.commit()
    return SampleResponse(created=len(ids), signal_ids=ids)
