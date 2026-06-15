from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class CampaignCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)
    description: str | None = None
    icp_description: str | None = None
    status: str = "draft"


class CampaignUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    description: str | None = None
    icp_description: str | None = None
    status: str | None = None


class CampaignResponse(BaseModel):
    id: UUID
    name: str
    description: str | None
    icp_description: str | None
    status: str
    display_status: str
    lead_count: int
    message_count: int
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


# --- ICP wizard: AI-assisted ICP generation ---


class AnalyzeSamplesRequest(BaseModel):
    domains: list[str] = Field(..., min_length=2, max_length=20)


class AnalyzeSamplesResponse(BaseModel):
    icp_title: str
    icp_description: str
    key_patterns: list[str]
    suggested_campaign_name: str


class GenerateIcpRequest(BaseModel):
    industry: str = Field(..., min_length=1, max_length=120)
    company_size: str = Field(..., min_length=1, max_length=60)
    region: str = Field(..., min_length=1, max_length=60)
    job_title: str = Field(..., min_length=1, max_length=120)
    problem_description: str = Field(..., min_length=1, max_length=2000)


class GenerateIcpResponse(BaseModel):
    icp_title: str
    icp_description: str


class SuggestIcpRequest(BaseModel):
    product_description: str = Field(..., min_length=30, max_length=2000)


class SuggestedIcpOption(BaseModel):
    title: str
    icp_description: str
    best_for: str
    estimated_market_size: str


class SuggestIcpResponse(BaseModel):
    options: list[SuggestedIcpOption]
