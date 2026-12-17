from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel

MemoryKind = Literal["email_sent", "reply", "note", "outcome"]


class TextRequest(BaseModel):
    text: str


class ReplyRequest(BaseModel):
    text: str
    occurred_at: datetime | None = None


class MemoryItemResponse(BaseModel):
    id: UUID
    kind: str
    direction: str
    intent: str | None = None
    text: str
    step: int | None = None
    occurred_at: datetime
    indexed: bool
    index_error: str | None = None


class LeadMemoryResponse(BaseModel):
    items: list[MemoryItemResponse]
    counts: dict[str, int]


class ReplyAnalysis(BaseModel):
    intent: str
    sentiment: str
    summary: str
    objection_type: str | None
    suggested_outcome: str
    suggested_next_step: str
    analysis_failed: bool


class ReplyResponse(BaseModel):
    message_id: UUID
    analysis: ReplyAnalysis
    actions: list[str]


class MemorySearchItem(BaseModel):
    id: UUID
    lead_id: UUID
    company_name: str
    contact_name: str | None
    kind: str
    direction: str
    intent: str | None
    snippet: str
    occurred_at: datetime
    score: float | None = None


class MemorySearchResponse(BaseModel):
    mode: Literal["semantic", "keyword"]
    configured: bool
    store: Literal["pinecone", "qdrant"] | None
    items: list[MemorySearchItem]


class ReindexResponse(BaseModel):
    indexed: int
    failed: int


class BackfillResponse(ReindexResponse):
    created: int


class MemoryStatusResponse(BaseModel):
    configured: bool
    store: Literal["pinecone", "qdrant"] | None
    backend: Literal["cloud", "server", "embedded"] | None
    location: str | None
    collection: str | None
    embed_model: str | None
    items_total: int
    items_indexed: int
    items_failed: int
    mode: Literal["semantic", "keyword"]
    last_error: str | None = None
