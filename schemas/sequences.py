from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class SequenceResponse(BaseModel):
    id: UUID
    lead_id: UUID
    campaign_id: UUID | None
    status: str
    current_step: int
    next_action_at: datetime | None
    stop_reason: str | None
    started_at: datetime | None

    model_config = ConfigDict(from_attributes=True)


class SequenceStep(BaseModel):
    step: int
    label: str
    state: Literal["sent", "draft_ready", "due", "scheduled", "cancelled"]
    due_at: datetime | None
    sent_at: datetime | None
    message_id: UUID | None


class LeadSequenceResponse(BaseModel):
    sequence: SequenceResponse | None
    steps: list[SequenceStep] = []


class FollowupQueueItem(BaseModel):
    message_id: UUID
    lead_id: UUID
    sequence_id: UUID
    company_name: str | None
    contact_name: str | None
    contact_email: str | None
    campaign_name: str | None
    step: int
    steps_total: int
    label: str
    status: str
    subject: str | None
    body: str
    quality_passed: bool | None
    quality_issues: list[str]
    quality_reviewed_by_llm: bool | None = None
    word_limit: int
    subject_max_chars: int
    angle_used: str | None
    why_this_works: str | None
    due_since: datetime


class OutcomeRequest(BaseModel):
    outcome: Literal["replied", "meeting_booked", "lost"]


class SequenceConfigResponse(BaseModel):
    enabled: bool
    schedule_days: list[int]
    dev_mode: bool
    interval_seconds: int


class MakeDueResponse(BaseModel):
    counts: dict[str, int]
    sequence: SequenceResponse | None
    steps: list[SequenceStep] = []
