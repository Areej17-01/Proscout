from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel


class LossReportItem(BaseModel):
    id: UUID
    lead_id: UUID | None = None
    campaign_id: UUID | None = None
    company_name: str
    contact_name: str | None = None
    loss_type: str | None = None
    stall_stage: str | None = None
    primary_reason: str | None = None
    confidence: str | None = None
    summary: str | None = None
    status: str
    error: str | None = None
    sample: bool = False
    version: int = 1
    analyzed_at: datetime | None = None
    notion_page_url: str | None = None


class LossReportDetail(LossReportItem):
    report: dict[str, Any] | None = None
    facts: dict[str, Any] | None = None
    sources: list[dict[str, Any]] = []


class LossReportList(BaseModel):
    items: list[LossReportItem]
    total: int
    sample_reports: int


class LeadLossReport(BaseModel):
    report: LossReportDetail | None = None
    can_analyze: bool
    auto_enabled: bool


class StaleResult(BaseModel):
    analyzed: int
    skipped: int
    remaining: int
    limit_reached: bool


class NotionExport(BaseModel):
    notion_page_url: str


class LossInsights(BaseModel):
    total: int
    low_sample: bool
    sample_reports: int
    by_reason: list[dict[str, Any]]
    by_stage: list[dict[str, Any]]
    by_contact_relevance: list[dict[str, Any]]
    by_signal_type: list[dict[str, Any]]
    by_variant_approach: list[dict[str, Any]]
    by_channel: list[dict[str, Any]]
    by_title_bucket: list[dict[str, Any]]
    top_industries: list[dict[str, Any]]
    avg_days_active: float | None = None
    avg_followups_sent: float | None = None
    caveats: list[str]
