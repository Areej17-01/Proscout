from datetime import date, datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field


class SignalItem(BaseModel):
    id: UUID
    company_name: str
    company_domain: str | None
    signal_type: str
    signal_strength: str
    trigger_reason: str
    fit_score: int | None
    fit_reason: str | None
    evidence_url: str | None
    evidence_host: str | None
    evidence_quote: str | None
    event_date: date | None
    matched_icp_points: list[str]
    campaign_id: UUID | None
    campaign_name: str | None
    status: str
    lead_id: UUID | None
    detected_at: datetime
    sample: bool


class SignalCounts(BaseModel):
    new: int = 0
    approved: int = 0
    dismissed: int = 0


class SignalListResponse(BaseModel):
    items: list[SignalItem]
    total: int
    counts: SignalCounts


class ScanQuery(BaseModel):
    type: str
    query: str
    why: str | None = None
    results: int | None = None
    error: str | None = None


class ScanResponse(BaseModel):
    scan_id: UUID
    created: int
    duplicates: int
    dropped: dict[str, int]
    credits_used: int
    queries: list[ScanQuery]
    signal_ids: list[UUID]


class ApproveRequest(BaseModel):
    domain: str | None = Field(default=None, max_length=255)


class ApproveResponse(BaseModel):
    signal: SignalItem
    lead_id: UUID
    created: bool


class LastScan(BaseModel):
    status: str
    created: int | None
    credits_used: int
    finished_at: datetime | None
    error: str | None


class SignalSettingsResponse(BaseModel):
    auto_scan: bool
    last_scan_at: datetime | None
    last_scan: LastScan | None


class SignalSettingsUpdate(BaseModel):
    auto_scan: bool


class BudgetResponse(BaseModel):
    used_today: int
    daily_cap: int
    max_per_scan: int
    tavily_configured: bool
    autoscan_enabled: bool
    interval_hours: int
    dev_mode: bool


class SampleResponse(BaseModel):
    created: int
    signal_ids: list[UUID]


def as_points(raw: Any) -> list[str]:
    points = raw.get("matched_icp_points") if isinstance(raw, dict) else None
    return [str(p) for p in points if str(p).strip()] if isinstance(points, list) else []
