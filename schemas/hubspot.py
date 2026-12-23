from datetime import datetime

from pydantic import BaseModel, Field


class HubSpotPipeline(BaseModel):
    label: str | None = None
    stage_new: str | None = None
    stage_booked: str | None = None
    stage_lost: str | None = None


class HubSpotIntegrationResponse(BaseModel):
    connected: bool
    hub_id: str | None = None
    token_masked: str | None = None
    # None when the token type cannot report its scopes (scopes_checked is then False).
    scopes_ok: bool | None = None
    scopes_checked: bool = False
    missing_scopes: list[str] = Field(default_factory=list)
    create_deals: bool = True
    log_notes: bool = True
    pipeline: HubSpotPipeline | None = None
    via_oauth: bool = False  # connected with "Connect with HubSpot" (one-click sign-in)


class HubSpotConnect(BaseModel):
    access_token: str = Field(min_length=1, max_length=500)
    create_deals: bool | None = None
    log_notes: bool | None = None


class HubSpotOptions(BaseModel):
    create_deals: bool | None = None
    log_notes: bool | None = None


class LeadHubSpotStatus(BaseModel):
    connected: bool
    synced: bool = False
    synced_at: datetime | None = None
    last_error: str | None = None
    contact_url: str | None = None
    company_url: str | None = None
    deal_url: str | None = None
