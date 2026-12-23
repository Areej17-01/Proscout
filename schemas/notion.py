from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field


class ReportsPage(BaseModel):
    id: str
    title: str


class ReportsPageUpdate(BaseModel):
    page_id: str | None = Field(default=None, max_length=500)


class NotionIntegrationResponse(BaseModel):
    connected: bool
    workspace_name: str | None = None
    bot_name: str | None = None
    token_masked: str | None = None
    reports_page: ReportsPage | None = None
    via_oauth: bool = False  # connected with "Connect with Notion" (one-click sign-in)


class NotionConnect(BaseModel):
    access_token: str = Field(min_length=1, max_length=500)


class NotionPageItem(BaseModel):
    id: str
    title: str
    url: str | None = None
    last_edited_time: datetime | None = None
    already_added: bool = False


class NotionPageList(BaseModel):
    items: list[NotionPageItem]
    next_cursor: str | None = None


class PlaybookCreate(BaseModel):
    page_id: str = Field(min_length=1, max_length=100)


class DigestCounts(BaseModel):
    value_props: int = 0
    proof_points: int = 0
    tone_rules: int = 0
    objections: int = 0


class CampaignRef(BaseModel):
    id: UUID
    name: str


class PlaybookSummary(BaseModel):
    id: UUID
    title: str | None = None
    url: str | None = None
    char_count: int | None = None
    truncated: bool = False
    last_synced_at: datetime | None = None
    source_edited_at: datetime | None = None
    last_error: str | None = None
    digest_ok: bool = False
    digest_counts: DigestCounts = Field(default_factory=DigestCounts)
    campaigns: list[CampaignRef] = Field(default_factory=list)


class PlaybookDetail(PlaybookSummary):
    digest: dict | None = None
    content_preview: str = ""


class PlaybookRef(BaseModel):
    id: UUID
    title: str | None = None


class CampaignPlaybookResponse(BaseModel):
    playbook: PlaybookRef | None = None


class CampaignPlaybookUpdate(BaseModel):
    playbook_id: UUID | None = None
