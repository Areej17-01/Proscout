"""Lost Deal Analyzer API (Feature 19). Clerk-authenticated, user-scoped.

POST   /api/v1/leads/{lead_id}/loss-analysis
GET    /api/v1/leads/{lead_id}/loss-report
GET    /api/v1/loss-reports
GET    /api/v1/loss-reports/{id}
POST   /api/v1/loss-reports/analyze-stale
POST   /api/v1/loss-reports/{id}/notion
GET    /api/v1/insights/losses
POST   /api/v1/dev/loss-reports/sample     development only
DELETE /api/v1/dev/loss-reports/sample     development only
"""

import logging
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import Select, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from agents.loss_analyzer import LossAnalysisError, analyze_loss, auto_enabled
from api.leads import get_current_user
from database.connection import get_db
from database.models import Lead, LossReport, Message, User
from integrations.notion_client import NotionError
from schemas.loss_reports import (
    LeadLossReport,
    LossInsights,
    LossReportDetail,
    LossReportItem,
    LossReportList,
    NotionExport,
    StaleResult,
)
from services.loss_export import export_error, export_report, reports_page
from services.loss_facts import hydrate_sources
from services.loss_insights import analyze_stale, get_loss_insights
from services.loss_samples import add_samples, remove_samples
from services.memory_service import SENT_STATUSES
from services.notion_playbooks import get_notion_integration, notion_token
from services.sequence_service import dev_mode

logger = logging.getLogger(__name__)

lead_loss_router = APIRouter(prefix="/api/v1/leads", tags=["loss reports"])
loss_reports_router = APIRouter(prefix="/api/v1/loss-reports", tags=["loss reports"])
insights_router = APIRouter(prefix="/api/v1/insights", tags=["loss reports"])

CurrentUser = Annotated[User, Depends(get_current_user)]
Db = Annotated[AsyncSession, Depends(get_db)]


def require_dev() -> None:
    if not dev_mode():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")


dev_loss_router = APIRouter(prefix="/api/v1/dev/loss-reports", tags=["dev"], dependencies=[Depends(require_dev)])


def _with_lead(user_id: UUID) -> Select:
    return (
        select(LossReport, Lead.company_name, Lead.contact_name)
        .outerjoin(Lead, Lead.id == LossReport.lead_id)
        .where(LossReport.user_id == user_id)
    )


def _fields(row: LossReport, company: str | None, contact: str | None) -> dict:
    names = ("id", "lead_id", "campaign_id", "loss_type", "stall_stage", "primary_reason", "confidence", "summary",
             "status", "error", "sample", "version", "analyzed_at", "notion_page_url")
    fallback = (row.report or {}).get("sample_company") if row.sample else None
    return {
        **{name: getattr(row, name) for name in names},
        "company_name": company or fallback or "Deleted lead",
        "contact_name": contact,
    }


async def _detail(row: LossReport, company: str | None, contact: str | None) -> LossReportDetail:
    report = dict(row.report or {})
    sources = await hydrate_sources(row.user_id, row.lead_id, report.pop("sources", []))
    return LossReportDetail(**_fields(row, company, contact), report=report or None, facts=row.facts, sources=sources)


# ------------------------------------------------------------------------- one lead


@lead_loss_router.post("/{lead_id}/loss-analysis", response_model=LossReportDetail)
async def analyze_lead(lead_id: UUID, user: CurrentUser, db: Db) -> LossReportDetail:
    user_id = user.id
    await db.rollback()  # no transaction stays open during the AI call
    try:
        await analyze_loss(user_id, lead_id)
    except LossAnalysisError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    row = (await db.execute(_with_lead(user_id).where(LossReport.lead_id == lead_id))).first()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lead not found")
    return await _detail(*row)


@lead_loss_router.get("/{lead_id}/loss-report", response_model=LeadLossReport)
async def get_lead_report(lead_id: UUID, user: CurrentUser, db: Db) -> LeadLossReport:
    if await db.scalar(select(Lead.id).where(Lead.id == lead_id, Lead.user_id == user.id)) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lead not found")
    row = (await db.execute(_with_lead(user.id).where(LossReport.lead_id == lead_id))).first()
    sent = await db.scalar(
        select(Message.id)
        .where(
            Message.lead_id == lead_id,
            Message.user_id == user.id,
            Message.channel == "email",
            Message.direction == "outbound",
            or_(Message.status.in_(SENT_STATUSES), Message.sent_at.is_not(None)),
        )
        .limit(1)
    )
    return LeadLossReport(
        report=await _detail(*row) if row else None, can_analyze=sent is not None, auto_enabled=auto_enabled()
    )


# -------------------------------------------------------------------------- reports


@loss_reports_router.get("", response_model=LossReportList)
async def list_reports(
    user: CurrentUser,
    db: Db,
    campaign_id: UUID | None = None,
    reason: str | None = None,
    stage: str | None = None,
    include_sample: bool = False,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> LossReportList:
    query = _with_lead(user.id)
    if not include_sample:
        query = query.where(LossReport.sample.is_(False))
    for column, value in (
        (LossReport.campaign_id, campaign_id), (LossReport.primary_reason, reason), (LossReport.stall_stage, stage)
    ):
        if value:
            query = query.where(column == value)
    total = await db.scalar(select(func.count()).select_from(query.with_only_columns(LossReport.id).subquery()))
    newest = func.coalesce(LossReport.analyzed_at, LossReport.created_at).desc()
    rows = (await db.execute(query.order_by(newest, LossReport.id).limit(limit).offset(offset))).all()
    samples = await db.scalar(
        select(func.count(LossReport.id)).where(LossReport.user_id == user.id, LossReport.sample.is_(True))
    )
    return LossReportList(
        items=[LossReportItem(**_fields(*row)) for row in rows], total=int(total or 0), sample_reports=int(samples or 0)
    )


@loss_reports_router.post("/analyze-stale", response_model=StaleResult)
async def analyze_stale_leads(user: CurrentUser, db: Db) -> dict:
    user_id = user.id
    await db.rollback()
    return await analyze_stale(user_id)


@loss_reports_router.get("/{report_id}", response_model=LossReportDetail)
async def get_report(report_id: UUID, user: CurrentUser, db: Db) -> LossReportDetail:
    row = (await db.execute(_with_lead(user.id).where(LossReport.id == report_id))).first()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Loss report not found")
    return await _detail(*row)


@loss_reports_router.post("/{report_id}/notion", response_model=NotionExport)
async def send_to_notion(report_id: UUID, user: CurrentUser, db: Db) -> NotionExport:
    # The row lock makes a second click wait and then get the page the first one created.
    row = (
        await db.execute(_with_lead(user.id).where(LossReport.id == report_id).with_for_update(of=LossReport))
    ).first()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Loss report not found")
    report, company, contact = row
    if report.notion_page_url:
        return NotionExport(notion_page_url=report.notion_page_url)
    if not report.primary_reason:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="This report failed. Analyze it again first.")
    integration = await get_notion_integration(db, user.id)
    if not notion_token(integration):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Notion is not connected. Connect it in Settings > Integrations.")
    if reports_page(integration) is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Choose a loss reports page first in Settings > Integrations > Notion.")
    try:
        url = await export_report(integration, report, _fields(report, company, contact)["company_name"])
    except NotionError as exc:
        logger.info("[LossAnalyzer] Notion export failed: %s %s", exc.status, exc.code)
        code = status.HTTP_400_BAD_REQUEST if exc.status in (400, 401, 403, 404) else status.HTTP_502_BAD_GATEWAY
        raise HTTPException(status_code=code, detail=export_error(exc)) from None
    report.notion_page_url = url
    await db.commit()
    return NotionExport(notion_page_url=url)


# ------------------------------------------------------------------------- patterns


@insights_router.get("/losses", response_model=LossInsights)
async def loss_insights(
    user: CurrentUser,
    days: Annotated[int, Query(ge=1, le=3650)] = 90,
    campaign_id: UUID | None = None,
    include_sample: bool = False,
) -> dict:
    return await get_loss_insights(user.id, days, campaign_id, include_sample)


# ------------------------------------------------------------------------------ dev


@dev_loss_router.post("/sample")
async def create_samples(user: CurrentUser) -> dict[str, int]:
    return {"created": await add_samples(user.id)}


@dev_loss_router.delete("/sample")
async def delete_samples(user: CurrentUser) -> dict[str, int]:
    return {"deleted": await remove_samples(user.id)}
