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
