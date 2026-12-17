"""Conversation memory API (Feature 18). Clerk-authenticated, user-scoped.

GET    /api/v1/leads/{lead_id}/memory
POST   /api/v1/leads/{lead_id}/memory/notes
POST   /api/v1/leads/{lead_id}/replies
DELETE /api/v1/memory/{item_id}          notes only
GET    /api/v1/memory/search
POST   /api/v1/memory/backfill
POST   /api/v1/memory/reindex
GET    /api/v1/memory/status
"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status

from api.leads import get_current_user
from database.models import MemoryItem, User
from schemas.memory import (
    BackfillResponse,
    LeadMemoryResponse,
    MemoryItemResponse,
    MemoryKind,
    MemorySearchResponse,
    MemoryStatusResponse,
    ReindexResponse,
    ReplyRequest,
    ReplyResponse,
    TextRequest,
)
from services import memory_service
from services.memory_service import MemoryRequestError

lead_memory_router = APIRouter(prefix="/api/v1/leads", tags=["memory"])
memory_router = APIRouter(prefix="/api/v1/memory", tags=["memory"])

CurrentUser = Annotated[User, Depends(get_current_user)]


def _http(exc: MemoryRequestError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.detail)


def _item(item: MemoryItem) -> MemoryItemResponse:
    return MemoryItemResponse(
        id=item.id,
        kind=item.kind,
        direction=item.direction,
        intent=(item.meta or {}).get("intent"),
        text=item.text,
        step=item.step,
        occurred_at=item.occurred_at,
        indexed=item.indexed_at is not None,
        index_error=item.index_error,
    )


@lead_memory_router.get("/{lead_id}/memory", response_model=LeadMemoryResponse)
async def get_lead_memory(lead_id: UUID, user: CurrentUser) -> LeadMemoryResponse:
    try:
        data = await memory_service.lead_memory(user.id, lead_id)
    except MemoryRequestError as exc:
        raise _http(exc) from exc
    return LeadMemoryResponse(items=[_item(item) for item in data["items"]], counts=data["counts"])


@lead_memory_router.post(
    "/{lead_id}/memory/notes", response_model=MemoryItemResponse, status_code=status.HTTP_201_CREATED
)
async def create_note(lead_id: UUID, payload: TextRequest, user: CurrentUser) -> MemoryItemResponse:
    try:
        return _item(await memory_service.add_note(user.id, lead_id, payload.text))
    except MemoryRequestError as exc:
        raise _http(exc) from exc


@lead_memory_router.post("/{lead_id}/replies", response_model=ReplyResponse, status_code=status.HTTP_201_CREATED)
async def create_reply(lead_id: UUID, payload: ReplyRequest, user: CurrentUser) -> dict:
    try:
        return await memory_service.log_reply(user.id, lead_id, payload.text, payload.occurred_at)
    except MemoryRequestError as exc:
        raise _http(exc) from exc


@memory_router.get("/search", response_model=MemorySearchResponse)
async def search(
    user: CurrentUser,
    q: Annotated[str, Query(min_length=1, max_length=500, pattern=r"\S")],
    lead_id: UUID | None = None,
    kind: MemoryKind | None = None,
    campaign_id: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 8,
) -> dict:
    return await memory_service.search_memory(user.id, q, lead_id, kind, campaign_id, limit)


@memory_router.get("/status", response_model=MemoryStatusResponse)
async def get_status(user: CurrentUser) -> dict:
    return await memory_service.memory_status(user.id)


@memory_router.post("/backfill", response_model=BackfillResponse)
async def backfill(user: CurrentUser) -> dict:
    return await memory_service.backfill(user.id)


@memory_router.post("/reindex", response_model=ReindexResponse)
async def reindex(user: CurrentUser) -> dict:
    return await memory_service.reindex_pending(user.id)


@memory_router.delete("/{item_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_item(item_id: UUID, user: CurrentUser) -> Response:
    try:
        await memory_service.delete_note(user.id, item_id)
    except MemoryRequestError as exc:
        raise _http(exc) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)
