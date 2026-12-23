"""HubSpot connection settings and per-lead sync status.

The access token is a secret: it is stored in user_integrations but never
returned (only "pat-...last4") and never logged.
"""

import logging
from datetime import UTC, datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from api.leads import get_current_user
from database.connection import get_db
from database.models import CrmLink, Lead, User, UserIntegration
from integrations.hubspot_client import HubSpotClient, HubSpotError
from schemas.hubspot import (
    HubSpotConnect,
    HubSpotIntegrationResponse,
    HubSpotOptions,
    HubSpotPipeline,
    LeadHubSpotStatus,
)
from services.crm_sync import (
    PROVIDER,
    discover_pipeline,
    get_hubspot_integration,
    is_connected,
    mask_token,
    missing_scopes,
    record_url,
    sync_lead,
)

from services.oauth import OAuthError, hubspot_access_token, revoke

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/integrations", tags=["integrations"])
lead_hubspot_router = APIRouter(prefix="/api/v1/leads", tags=["leads"])

NOT_A_TOKEN = "That does not look like a HubSpot private app token"
TOKEN_REJECTED = "HubSpot did not accept this token. Copy it again from HubSpot and paste the whole key."
UNREACHABLE = "Could not reach HubSpot. Try again in a moment."


def _response(row: UserIntegration | None) -> HubSpotIntegrationResponse:
    if not is_connected(row):
        return HubSpotIntegrationResponse(connected=False)
    config = row.config or {}
    scopes = config.get("scopes")
    missing = missing_scopes(scopes)
    labels = config.get("stage_labels") or {}
    pipeline = None
    if config.get("pipeline_id"):
        pipeline = HubSpotPipeline(
            label=config.get("pipeline_label"),
            stage_new=labels.get(config.get("stage_new") or ""),
            stage_booked=labels.get(config.get("stage_booked") or ""),
            stage_lost=labels.get(config.get("stage_lost") or ""),
        )
    return HubSpotIntegrationResponse(
        connected=True,
        hub_id=config.get("hub_id"),
        token_masked=mask_token(config.get("access_token")),
        scopes_ok=(not missing) if scopes is not None else None,
        scopes_checked=scopes is not None,
        missing_scopes=missing,
        create_deals=bool(config.get("create_deals", True)),
        log_notes=bool(config.get("log_notes", True)),
        pipeline=pipeline,
        via_oauth=config.get("auth") == "oauth",
    )


async def _inspect_token(token: str) -> dict:
    """hub_id, scopes and pipeline for a token. Raises HTTPException with a clear message."""
    async with HubSpotClient(token) as client:
        try:
            try:
                info = await client.token_info()
            except HubSpotError as exc:
                if exc.status not in (400, 404):
                    raise
                # Not a legacy private app token (e.g. a service key): it can still be
                # valid; confirm it against the account endpoint instead.
                info = await client.account_details()
            if not info.get("ui_domain"):
                # Best effort: the account's UI domain (EU accounts use app-eu1) for record links.
                try:
                    info["ui_domain"] = (await client.account_details()).get("ui_domain")
                except HubSpotError:
                    info["ui_domain"] = None
        except HubSpotError as exc:
            if exc.status in (400, 401, 403, 404):
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=TOKEN_REJECTED) from None
            logger.info("[HubSpot] failed: %s %s", exc.status, exc.message)
            raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=UNREACHABLE) from None
        if not info.get("hub_id"):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=TOKEN_REJECTED)

        try:
            pipeline = await discover_pipeline(client)
        except HubSpotError as exc:
            # Missing deal scopes: still connect; deals are skipped until fixed.
            logger.info("[HubSpot] failed: %s %s", exc.status, exc.message)
            pipeline = {}
    return {**info, **pipeline}


async def _save(db: AsyncSession, user: User, row: UserIntegration | None, config: dict) -> UserIntegration:
    if row is None:
        row = UserIntegration(user_id=user.id, provider=PROVIDER, config=config, enabled=True)
        db.add(row)
    else:
        row.config = config  # new dict so the JSON column is marked dirty
        row.enabled = True
        row.updated_at = datetime.now(UTC)
    await db.commit()
    return row


@router.get("/hubspot", response_model=HubSpotIntegrationResponse)
async def get_hubspot(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> HubSpotIntegrationResponse:
    return _response(await get_hubspot_integration(db, user.id))


@router.put("/hubspot", response_model=HubSpotIntegrationResponse)
async def put_hubspot(
    payload: HubSpotConnect,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> HubSpotIntegrationResponse:
    token = payload.access_token.strip()
    if not token.startswith("pat-") or any(ch.isspace() for ch in token):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=NOT_A_TOKEN)

    found = await _inspect_token(token)
    row = await get_hubspot_integration(db, user.id)
    previous = dict(row.config or {}) if row is not None else {}
    config = {
        "access_token": token,
        "hub_id": found.get("hub_id"),
        "ui_domain": found.get("ui_domain"),
        "scopes": found.get("scopes"),
        "pipeline_id": found.get("pipeline_id"),
        "pipeline_label": found.get("pipeline_label"),
        "stage_new": found.get("stage_new"),
        "stage_booked": found.get("stage_booked"),
        "stage_lost": found.get("stage_lost"),
        "stage_labels": found.get("stage_labels") or {},
        "create_deals": payload.create_deals if payload.create_deals is not None else previous.get("create_deals", True),
        "log_notes": payload.log_notes if payload.log_notes is not None else previous.get("log_notes", True),
    }
    if previous.get("auth") == "oauth":
        await revoke("hubspot", previous)  # a pasted token replaces a one-click connection
    row = await _save(db, user, row, config)
    return _response(row)


@router.patch("/hubspot", response_model=HubSpotIntegrationResponse)
async def patch_hubspot(
    payload: HubSpotOptions,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> HubSpotIntegrationResponse:
    row = await get_hubspot_integration(db, user.id)
    if not is_connected(row):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="HubSpot is not connected")
    config = dict(row.config or {})
    if payload.create_deals is not None:
        config["create_deals"] = payload.create_deals
    if payload.log_notes is not None:
        config["log_notes"] = payload.log_notes
    row = await _save(db, user, row, config)
    return _response(row)


@router.post("/hubspot/test", response_model=HubSpotIntegrationResponse)
async def test_hubspot(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> HubSpotIntegrationResponse:
    row = await get_hubspot_integration(db, user.id)
    if not is_connected(row):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="HubSpot is not connected")
    config = dict(row.config or {})
    try:
        token = await hubspot_access_token(user.id) or config["access_token"]
    except OAuthError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=exc.message) from None
    await db.refresh(row)  # a refresh may have saved new tokens
    config = dict(row.config or {})
    found = await _inspect_token(token)
    for key in ("hub_id", "ui_domain", "scopes", "pipeline_id", "pipeline_label", "stage_new", "stage_booked", "stage_lost"):
        config[key] = found.get(key)
    if found.get("scopes") is None and config.get("auth") == "oauth":
        config["scopes"] = (row.config or {}).get("scopes")  # OAuth tokens can't report scopes; keep the granted list
    config["stage_labels"] = found.get("stage_labels") or {}
    row = await _save(db, user, row, config)
    return _response(row)


@router.delete("/hubspot", status_code=status.HTTP_204_NO_CONTENT)
async def delete_hubspot(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Response:
    row = await get_hubspot_integration(db, user.id)
    if row is not None:
        await revoke("hubspot", dict(row.config or {}))  # one-click connections are revoked at HubSpot too
        await db.delete(row)
        await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ----------------------------------------------------------------- per lead


async def _lead_status(db: AsyncSession, user_id: UUID, lead_id: UUID) -> LeadHubSpotStatus:
    lead_exists = await db.scalar(select(Lead.id).where(Lead.id == lead_id, Lead.user_id == user_id))
    if lead_exists is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lead not found")
    row = await get_hubspot_integration(db, user_id)
    if not is_connected(row):
        return LeadHubSpotStatus(connected=False)
    hub_id = (row.config or {}).get("hub_id")
    domain = (row.config or {}).get("ui_domain")
    link = await db.scalar(
        select(CrmLink).where(CrmLink.lead_id == lead_id, CrmLink.provider == PROVIDER)
    )
    if link is None:
        return LeadHubSpotStatus(connected=True)
    same_hub = (link.hub_id or "") == (hub_id or "")
    return LeadHubSpotStatus(
        connected=True,
        synced=bool(same_hub and link.synced_at),
        synced_at=link.synced_at if same_hub else None,
        last_error=link.last_error if same_hub else None,
        contact_url=record_url(hub_id, "0-1", link.contact_id, domain) if same_hub else None,
        company_url=record_url(hub_id, "0-2", link.company_id, domain) if same_hub else None,
        deal_url=record_url(hub_id, "0-3", link.deal_id, domain) if same_hub else None,
    )


@lead_hubspot_router.get("/{lead_id}/hubspot", response_model=LeadHubSpotStatus)
async def get_lead_hubspot(
    lead_id: UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> LeadHubSpotStatus:
    return await _lead_status(db, user.id, lead_id)


@lead_hubspot_router.post("/{lead_id}/hubspot/sync", response_model=LeadHubSpotStatus)
async def sync_lead_hubspot(
    lead_id: UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> LeadHubSpotStatus:
    user_id = user.id  # read before rollback expires the ORM object
    current = await _lead_status(db, user_id, lead_id)  # 404s for someone else's lead
    if not current.connected:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="HubSpot is not connected")
    await db.rollback()  # do not hold a transaction open while HubSpot is called
    error = await sync_lead(user_id, lead_id, "manual")
    result = await _lead_status(db, user_id, lead_id)
    if error and not result.last_error:
        result.last_error = error
    return result
