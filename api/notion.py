"""Notion connection, page search, playbooks and campaign <-> playbook links.

The Notion token is a secret: stored in user_integrations, never returned
(only a masked form) and never logged. Nothing here writes to Notion; loss reports
are exported by api/loss_reports.py to the page chosen with PUT /notion/reports-page.
"""

import logging
import re
from datetime import UTC, datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from api.leads import get_current_user
from database.connection import get_db
from database.models import Campaign, CampaignPlaybook, Playbook, User, UserIntegration
from integrations.notion_client import NotionClient, NotionError
from schemas.notion import (
    CampaignPlaybookResponse,
    CampaignPlaybookUpdate,
    CampaignRef,
    DigestCounts,
    NotionConnect,
    NotionIntegrationResponse,
    NotionPageItem,
    NotionPageList,
    PlaybookCreate,
    PlaybookDetail,
    PlaybookRef,
    PlaybookSummary,
    ReportsPageUpdate,
)
from services.loss_export import reports_page
from services.notion_playbooks import (
    PROVIDER,
    digest_counts,
    friendly_error,
    get_notion_integration,
    notion_token,
    sync_playbook,
)

logger = logging.getLogger(__name__)

integration_router = APIRouter(prefix="/api/v1/integrations", tags=["integrations"])
notion_router = APIRouter(prefix="/api/v1/notion", tags=["notion"])
playbooks_router = APIRouter(prefix="/api/v1/playbooks", tags=["playbooks"])
campaign_playbook_router = APIRouter(prefix="/api/v1/campaigns", tags=["campaigns"])

TOKEN_REJECTED = "Notion rejected this token"
NOT_CONNECTED = "Notion is not connected"
PREVIEW_CHARS = 1500
_HEX32 = re.compile(r"^[0-9a-f]{32}$")


def mask_token(token: str | None) -> str | None:
    if not token:
        return None
    prefix = token.split("_", 1)[0] + "_" if "_" in token[:8] else ""
    return f"{prefix}...{token[-4:]}"


def normalize_page_id(value: str) -> str | None:
    """Accept a dashed or undashed id (or a Notion URL ending in one) and return the dashed form."""
    match = re.search(r"([0-9a-fA-F]{8}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{12})(?:\?|$)", value.strip())
    raw = (match.group(1) if match else value).replace("-", "").lower()
    if not _HEX32.match(raw):
        return None
    return f"{raw[:8]}-{raw[8:12]}-{raw[12:16]}-{raw[16:20]}-{raw[20:]}"


def _integration_response(row: UserIntegration | None) -> NotionIntegrationResponse:
    token = notion_token(row)
    if not token:
        return NotionIntegrationResponse(connected=False)
    config = row.config or {}
    return NotionIntegrationResponse(
        connected=True,
        workspace_name=config.get("workspace_name"),
        bot_name=config.get("bot_name"),
        token_masked=mask_token(token),
        reports_page=reports_page(row),
        via_oauth=config.get("auth") == "oauth",
    )


async def _require_token(db: AsyncSession, user_id: UUID) -> str:
    token = notion_token(await get_notion_integration(db, user_id))
    if not token:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=NOT_CONNECTED)
    return token


async def _summaries(db: AsyncSession, user_id: UUID, playbook_ids: list[UUID] | None = None) -> list[tuple[Playbook, PlaybookSummary]]:
    query = select(Playbook).where(Playbook.user_id == user_id).order_by(Playbook.created_at.desc())
    if playbook_ids is not None:
        query = query.where(Playbook.id.in_(playbook_ids))
    rows = list((await db.scalars(query)).all())
    links: dict[UUID, list[CampaignRef]] = {row.id: [] for row in rows}
    if rows:
        result = await db.execute(
            select(CampaignPlaybook.playbook_id, Campaign.id, Campaign.name)
            .join(Campaign, Campaign.id == CampaignPlaybook.campaign_id)
            .where(CampaignPlaybook.playbook_id.in_(list(links)), Campaign.user_id == user_id)
            .order_by(Campaign.name)
        )
        for playbook_id, campaign_id, name in result.all():
            links[playbook_id].append(CampaignRef(id=campaign_id, name=name or "Untitled campaign"))
    return [
        (
            row,
            PlaybookSummary(
                id=row.id,
                title=row.title,
                url=row.url,
                char_count=row.char_count,
                truncated=bool(row.truncated),
                last_synced_at=row.last_synced_at,
                source_edited_at=row.source_edited_at,
                last_error=row.last_error,
                digest_ok=bool(row.digest),
                digest_counts=DigestCounts(**digest_counts(row.digest)),
                campaigns=links[row.id],
            ),
        )
        for row in rows
    ]


async def _summary(db: AsyncSession, user_id: UUID, playbook_id: UUID) -> PlaybookSummary:
    found = await _summaries(db, user_id, [playbook_id])
    if not found:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Playbook not found")
    return found[0][1]


# ----------------------------------------------------------------- integration


@integration_router.get("/notion", response_model=NotionIntegrationResponse)
async def get_notion(
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> NotionIntegrationResponse:
    return _integration_response(await get_notion_integration(db, user.id))


@integration_router.put("/notion", response_model=NotionIntegrationResponse)
async def put_notion(
    payload: NotionConnect, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> NotionIntegrationResponse:
    token = payload.access_token.strip()
    if not token or any(ch.isspace() for ch in token):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=TOKEN_REJECTED)
    try:
        async with NotionClient(token) as client:
            info = await client.me()
    except NotionError as exc:
        logger.info("[Notion] failed: %s %s", exc.status, exc.code)
        if exc.status in (400, 401, 403, 404):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=TOKEN_REJECTED) from None
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=friendly_error(exc)) from None

    row = await get_notion_integration(db, user.id)
    config = {"access_token": token, "workspace_name": info.get("workspace_name"), "bot_name": info.get("bot_name")}
    if row is None:
        row = UserIntegration(user_id=user.id, provider=PROVIDER, config=config, enabled=True)
        db.add(row)
    else:
        # A new token for the same workspace keeps the chosen loss reports page.
        if reports_page(row) and (row.config or {}).get("workspace_name") == config["workspace_name"]:
            config["reports_page"] = reports_page(row)
        row.config = config
        row.enabled = True
        row.updated_at = datetime.now(UTC)
    await db.commit()
    return _integration_response(row)


@integration_router.put("/notion/reports-page", response_model=NotionIntegrationResponse)
async def put_reports_page(
    payload: ReportsPageUpdate, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> NotionIntegrationResponse:
    """Choose the page loss reports are created under; null clears it."""
    token = await _require_token(db, user.id)
    chosen = None
    if payload.page_id:
        page_id = normalize_page_id(payload.page_id)
        if page_id is None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="That is not a Notion page id")
        try:
            async with NotionClient(token) as client:
                page = await client.get_page(page_id)
        except NotionError as exc:
            logger.info("[Notion] failed: %s %s", exc.status, exc.code)
            code = status.HTTP_400_BAD_REQUEST if exc.status in (400, 401, 403, 404) else status.HTTP_502_BAD_GATEWAY
            raise HTTPException(status_code=code, detail=friendly_error(exc)) from None
        if NotionClient.is_trashed(page):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="This page is in the Notion trash")
        chosen = {"id": page_id, "title": NotionClient.page_title(page) or "Untitled"}
    row = await get_notion_integration(db, user.id)
    row.config = {**{k: v for k, v in (row.config or {}).items() if k != "reports_page"}, **({"reports_page": chosen} if chosen else {})}
    row.updated_at = datetime.now(UTC)
    await db.commit()
    return _integration_response(row)


@integration_router.delete("/notion", status_code=status.HTTP_204_NO_CONTENT)
async def delete_notion(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> Response:
    row = await get_notion_integration(db, user.id)
    if row is not None:
        await db.delete(row)  # stored playbooks stay and keep working
        await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ----------------------------------------------------------------- page search


@notion_router.get("/pages", response_model=NotionPageList)
async def search_notion_pages(
    q: str | None = Query(default=None, max_length=200),
    cursor: str | None = Query(default=None, max_length=500),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> NotionPageList:
    token = await _require_token(db, user.id)
    added = {s.replace("-", "") for s in (await db.scalars(select(Playbook.source).where(Playbook.user_id == user.id))).all()}
    await db.rollback()
    try:
        async with NotionClient(token) as client:
            data = await client.search_pages((q or "").strip() or None, cursor)
    except NotionError as exc:
        logger.info("[Notion] failed: %s %s", exc.status, exc.code)
        code = status.HTTP_400_BAD_REQUEST if exc.status in (400, 401, 403, 404) else status.HTTP_502_BAD_GATEWAY
        raise HTTPException(status_code=code, detail=friendly_error(exc)) from None
    items = []
    for page in data["results"]:
        page_id = str(page.get("id") or "")
        if not page_id:
            continue
        items.append(
            NotionPageItem(
                id=page_id,
                title=NotionClient.page_title(page) or "Untitled",
                url=page.get("url"),
                last_edited_time=page.get("last_edited_time"),
                already_added=page_id.replace("-", "") in added,
            )
        )
    return NotionPageList(items=items, next_cursor=data.get("next_cursor"))


# ----------------------------------------------------------------- playbooks


@playbooks_router.get("", response_model=list[PlaybookSummary])
async def list_playbooks(
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> list[PlaybookSummary]:
    return [summary for _, summary in await _summaries(db, user.id)]


@playbooks_router.post("", response_model=PlaybookSummary, status_code=status.HTTP_201_CREATED)
async def create_playbook(
    payload: PlaybookCreate, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> PlaybookSummary:
    user_id = user.id
    page_id = normalize_page_id(payload.page_id)
    if page_id is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="That is not a Notion page id")
    await _require_token(db, user_id)
    existing = await db.scalar(
        select(Playbook.id).where(Playbook.user_id == user_id, Playbook.source == page_id)
    )
    if existing is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This page is already a playbook")
    row = Playbook(user_id=user_id, source=page_id, truncated=False)
    db.add(row)
    await db.commit()
    playbook_id = row.id

    # Do not hold a transaction open while Notion and the LLM are called.
    error = await sync_playbook(user_id, playbook_id, force=True)
    db.expire_all()
    fresh = await db.get(Playbook, playbook_id)
    if fresh is not None and fresh.content_text is None:
        # Nothing could be read (usually: the page is not shared). Do not keep an empty playbook.
        await db.delete(fresh)
        await db.commit()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=error or "Could not read the page")
    return await _summary(db, user_id, playbook_id)


@playbooks_router.get("/{playbook_id}", response_model=PlaybookDetail)
async def get_playbook(
    playbook_id: UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> PlaybookDetail:
    found = await _summaries(db, user.id, [playbook_id])
    if not found:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Playbook not found")
    row, summary = found[0]
    return PlaybookDetail(
        **summary.model_dump(), digest=row.digest, content_preview=(row.content_text or "")[:PREVIEW_CHARS]
    )


@playbooks_router.post("/{playbook_id}/sync", response_model=PlaybookSummary)
async def sync_playbook_now(
    playbook_id: UUID,
    force: bool = Query(default=False),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> PlaybookSummary:
    user_id = user.id
    await _summary(db, user_id, playbook_id)  # 404 for someone else's playbook
    await db.rollback()
    await sync_playbook(user_id, playbook_id, force=force)
    db.expire_all()
    return await _summary(db, user_id, playbook_id)


@playbooks_router.delete("/{playbook_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_playbook(
    playbook_id: UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> Response:
    row = await db.scalar(select(Playbook).where(Playbook.id == playbook_id, Playbook.user_id == user.id))
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Playbook not found")
    await db.delete(row)  # campaign links go with it (ON DELETE CASCADE)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ----------------------------------------------------------------- campaign link


async def _campaign_playbook(db: AsyncSession, user_id: UUID, campaign_id: UUID) -> CampaignPlaybookResponse:
    campaign = await db.scalar(select(Campaign.id).where(Campaign.id == campaign_id, Campaign.user_id == user_id))
    if campaign is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Campaign not found")
    row = (
        await db.execute(
            select(Playbook.id, Playbook.title)
            .join(CampaignPlaybook, CampaignPlaybook.playbook_id == Playbook.id)
            .where(CampaignPlaybook.campaign_id == campaign_id, Playbook.user_id == user_id)
        )
    ).first()
    return CampaignPlaybookResponse(playbook=PlaybookRef(id=row[0], title=row[1]) if row else None)


@campaign_playbook_router.get("/{campaign_id}/playbook", response_model=CampaignPlaybookResponse)
async def get_campaign_playbook(
    campaign_id: UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> CampaignPlaybookResponse:
    return await _campaign_playbook(db, user.id, campaign_id)


@campaign_playbook_router.put("/{campaign_id}/playbook", response_model=CampaignPlaybookResponse)
async def put_campaign_playbook(
    campaign_id: UUID,
    payload: CampaignPlaybookUpdate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> CampaignPlaybookResponse:
    user_id = user.id
    await _campaign_playbook(db, user_id, campaign_id)  # 404 for someone else's campaign
    link = await db.get(CampaignPlaybook, campaign_id)
    if payload.playbook_id is None:
        if link is not None:
            await db.delete(link)
    else:
        owned = await db.scalar(
            select(Playbook.id).where(Playbook.id == payload.playbook_id, Playbook.user_id == user_id)
        )
        if owned is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Playbook not found")
        if link is None:
            db.add(CampaignPlaybook(campaign_id=campaign_id, playbook_id=payload.playbook_id))
        else:
            link.playbook_id = payload.playbook_id
    await db.commit()
    return await _campaign_playbook(db, user_id, campaign_id)
