from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, Field


def utc_now() -> datetime:
    return datetime.now(UTC)


class AgentName(StrEnum):
    signal_watcher = "signal_watcher"
    lead_researcher = "lead_researcher"
    persona_builder = "persona_builder"
    channel_router = "channel_router"
    message_writer = "message_writer"
    outreach_executor = "outreach_executor"
    followup_scheduler = "followup_scheduler"
    conversation_memory = "conversation_memory"
    lost_deal_analyzer = "lost_deal_analyzer"
    crm_logger = "crm_logger"


class SignalStrength(StrEnum):
    low = "low"
    medium = "medium"
    high = "high"


class Channel(StrEnum):
    email = "email"
    whatsapp = "whatsapp"


class Direction(StrEnum):
    inbound = "inbound"
    outbound = "outbound"


class A2AMessage(BaseModel):
    source_agent: AgentName | str
    target_agent: AgentName | str | None = None
    event_type: str
    payload: dict[str, Any] = Field(default_factory=dict)
    timestamp: datetime = Field(default_factory=utc_now)
    trace_id: str = Field(default_factory=lambda: uuid4().hex)


class BuyingSignal(BaseModel):
    company: str
    signal_type: str
    signal_strength: SignalStrength = SignalStrength.medium
    trigger_reason: str
    detected_at: datetime = Field(default_factory=utc_now)


class Contact(BaseModel):
    name: str
    title: str | None = None
    email: str | None = None
    phone: str | None = None
    linkedin_url: str | None = None


class LeadProfile(BaseModel):
    company: str
    domain: str | None = None
    contacts: list[Contact] = Field(default_factory=list)
    firmographics: dict[str, Any] = Field(default_factory=dict)
    tech_stack: list[str] = Field(default_factory=list)
    positioning_language: list[str] = Field(default_factory=list)
    pain_signals: list[str] = Field(default_factory=list)
    hubspot_exists: bool = False


class PersonaProfile(BaseModel):
    name: str
    role: str | None = None
    communication_style: str | None = None
    pain_points: list[str] = Field(default_factory=list)
    likely_objections: list[str] = Field(default_factory=list)
    preferred_channel: Channel | None = None
    persona_score: dict[str, int] = Field(default_factory=dict)


class ChannelDecision(BaseModel):
    primary_channel: Channel
    fallback_channel: Channel | None = None
    rationale: str


class MessageVariant(BaseModel):
    label: str
    body: str
    subject_line: str | None = None


class MessageVariants(BaseModel):
    channel: Channel
    variants: list[MessageVariant]
    subject_lines: list[str] = Field(default_factory=list)
    recommended_variant: str | None = None


class SendReceipt(BaseModel):
    message_id: str
    channel: Channel
    lead_id: str
    campaign_id: str
    timestamp: datetime = Field(default_factory=utc_now)


class ConversationEvent(BaseModel):
    lead_id: str
    campaign_id: str | None = None
    channel: Channel
    direction: Direction
    text: str
    timestamp: datetime = Field(default_factory=utc_now)
    outcome: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)

