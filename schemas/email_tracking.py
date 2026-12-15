from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel


class WebhookStatusResponse(BaseModel):
    configured: bool
    endpoint_url: str | None
    last_event_at: datetime | None
    events_24h: int
    unmatched_24h: int
    last_error: str | None


class EmailRates(BaseModel):
    delivery: float | None
    open: float | None
    bounce: float | None


class EmailStatsResponse(BaseModel):
    days: int
    mode: str
    sent: int
    delivered: int
    opened: int
    clicked: int
    bounced: int
    complained: int
    failed: int
    rates: EmailRates


SimulatedEvent = Literal["sent", "delivered", "opened", "clicked", "bounced_hard", "bounced_soft", "complained", "failed"]


class SimulateRequest(BaseModel):
    message_id: UUID
    event: SimulatedEvent
    treat_as_live: bool = False


class SimulateResponse(BaseModel):
    duplicate: bool
    matched: bool
    status_after: str | None = None
    actions: list[str]
