from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


CompanySize = Literal["1-10", "11-50", "51-200", "201-500", "500+"]
SignalType = Literal["manual", "hiring", "funding", "news", "tech_change"]
SignalStrength = Literal["high", "medium", "low"]


class LeadCreate(BaseModel):
    company_name: str = Field(..., min_length=1, max_length=120)
    company_domain: str | None = None
    company_size: CompanySize | None = None
    industry: str | None = None
    country: str | None = None
    campaign_id: UUID | None = None
    contact_name: str | None = None
    contact_title: str | None = None
    contact_email: str | None = None
    contact_linkedin: str | None = None
    signal_type: SignalType | None = None
    signal_strength: SignalStrength | None = None
    notes: str | None = None


class LeadUpdate(BaseModel):
    company_name: str | None = Field(default=None, min_length=1, max_length=120)
    company_domain: str | None = None
    company_size: CompanySize | None = None
    industry: str | None = None
    country: str | None = None
    campaign_id: UUID | None = None
    contact_name: str | None = None
    contact_title: str | None = None
    contact_email: str | None = None
    contact_linkedin: str | None = None
    signal_type: SignalType | None = None
    signal_strength: SignalStrength | None = None
    notes: str | None = None
    status: str | None = Field(default=None, max_length=50)


class LeadResponse(BaseModel):
    id: UUID
    company_name: str
    company_domain: str | None
    company_size: str | None
    industry: str | None
    country: str | None
    campaign_id: UUID | None
    campaign_name: str | None
    contact_name: str | None
    contact_title: str | None
    contact_email: str | None
    contact_linkedin: str | None
    status: str
    signal_type: str | None
    signal_strength: str | None
    notes: str | None
    has_profile: bool
    has_persona: bool
    message_count: int
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class LeadListResponse(BaseModel):
    items: list[LeadResponse]
    total: int


class LeadBulkCreate(BaseModel):
    leads: list[LeadCreate] = Field(..., max_length=500)


class CSVImportResponse(BaseModel):
    imported: int
    skipped: int
    errors: list[str]


class CompanySearchRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=120)


class CompanySearchResponse(BaseModel):
    existing: LeadResponse | None
