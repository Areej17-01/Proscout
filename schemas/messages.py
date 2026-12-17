from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class MessageResponse(BaseModel):
    id: UUID
    lead_id: UUID
    campaign_id: UUID | None
    channel: str
    direction: str
    subject: str | None
    body: str
    status: str
    variant: str | None
    sent_at: datetime | None
    provider_message_id: str | None = None
    sent_to: str | None = None
    send_mode: str | None = None
    send_error: str | None = None
    step: int = 0
    sequence_id: UUID | None = None
    meta: dict | None = None
    created_at: datetime
    # Delivery tracking (Feature 17)
    delivered_at: datetime | None = None
    opened_at: datetime | None = None
    open_count: int = 0
    clicked_at: datetime | None = None
    click_count: int = 0
    bounced_at: datetime | None = None
    bounce_type: str | None = None
    bounce_message: str | None = None
    complained_at: datetime | None = None
    last_event_at: datetime | None = None

    model_config = ConfigDict(from_attributes=True)


class MessageListItem(MessageResponse):
    company_name: str | None = None
    contact_name: str | None = None
    contact_email: str | None = None


class MessageListResponse(BaseModel):
    items: list[MessageListItem]
    total: int


class MessageUpdate(BaseModel):
    subject: str | None = Field(default=None, max_length=500)
    body: str | None = Field(default=None, min_length=1)


class MessageSendResponse(BaseModel):
    status: str
    mode: str
    sent_to: str
    provider_message_id: str
    sent_today: int
    daily_limit: int
    message: MessageResponse


class EmailStatusResponse(BaseModel):
    configured: bool
    mode: str
    from_: str | None = Field(default=None, alias="from")
    test_recipient: str | None
    daily_limit: int
    sent_today: int
    remaining: int
    live_ready: bool
    live_blockers: list[str]

    model_config = ConfigDict(populate_by_name=True)


class SuppressionResponse(BaseModel):
    id: UUID
    email: str
    reason: str
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)
