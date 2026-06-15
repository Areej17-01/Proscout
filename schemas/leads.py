from datetime import datetime
from typing import Any
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


CompanySize = Literal["1-10", "11-50", "51-200", "201-500", "500+"]
SignalType = Literal["manual", "hiring", "funding", "news", "tech_change"]
SignalStrength = Literal["high", "medium", "low"]


class LeadCreate(BaseModel):
    """Minimal lead input — the user provides a company (domain or name) and an
    optional campaign/notes. Agents enrich everything else later."""

    company_domain: str | None = Field(default=None, max_length=255)
    company_name: str | None = Field(default=None, max_length=120)
    campaign_id: UUID | None = None
    notes: str | None = None

    @model_validator(mode="after")
    def require_domain_or_name(self) -> "LeadCreate":
        has_domain = bool((self.company_domain or "").strip())
        has_name = bool((self.company_name or "").strip())
        if not (has_domain or has_name):
            raise ValueError("Provide a company domain or name")
        return self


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
    persona_overall_fit: int | None = None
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


class LeadProfileResponse(BaseModel):
    id: UUID
    lead_id: UUID
    raw_enrichment: dict[str, Any] | None
    persona_profile: dict[str, Any] | None
    tech_stack: list[Any] | dict[str, Any] | None
    pain_signals: list[Any] | dict[str, Any] | None
    cached_at: datetime | None
    lead: LeadResponse


class AgentRunResponse(BaseModel):
    id: UUID
    agent_name: str
    status: str
    input: dict[str, Any] | None
    output: dict[str, Any] | None
    error: str | None
    tokens_used: int | None
    duration_ms: int | None
    created_at: datetime


class ResearchLeadResponse(BaseModel):
    status: str
    lead_id: UUID
    message: str
    profile: dict[str, Any] | None = None


class PersonaBuildResponse(BaseModel):
    status: str
    lead_id: UUID
    message: str
    persona: dict[str, Any]


class PersonaResponse(BaseModel):
    persona: dict[str, Any]
    built_at: datetime | str | None
    contact_name: str | None
    contact_title: str | None


class PersonaCacheClearResponse(BaseModel):
    status: str
