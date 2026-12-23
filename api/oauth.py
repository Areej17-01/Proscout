"""One-click Connect for Slack, HubSpot and Notion (see services/oauth.py for the flow).

GET  /api/v1/oauth/providers              which providers can use one-click Connect
POST /api/v1/oauth/{provider}/start       (Clerk) a one-time URL that begins the sign-in
GET  /api/v1/oauth/{provider}/begin       sets the browser cookie, redirects to the provider
GET  /api/v1/oauth/{provider}/callback    the provider sends the browser back here

The callback always ends on the console with ?connected=<provider> or
?oauth_error=<message>&provider=<provider>, never with a raw error page.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession

from api.leads import get_current_user
from database.connection import AsyncSessionLocal
from database.models import User, UserIntegration
from services import oauth
from services.oauth import COOKIE_NAME, COOKIE_PATH, OAuthError

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/oauth", tags=["integrations"])


def _back(provider: str, *, error: str | None = None) -> RedirectResponse:
    params = {"provider": provider, "oauth_error": error} if error else {"connected": provider}
    resp = RedirectResponse(oauth.console_url(params), status_code=status.HTTP_303_SEE_OTHER)
    resp.delete_cookie(COOKIE_NAME, path=COOKIE_PATH)
    return resp


@router.get("/providers")
async def providers(user: User = Depends(get_current_user)) -> dict[str, Any]:
    return {key: oauth.provider_status(key) for key in oauth.PROVIDERS}


@router.post("/{provider}/start")
async def start(provider: str, user: User = Depends(get_current_user)) -> dict[str, str]:
    if provider not in oauth.PROVIDERS:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Unknown provider")
    info = oauth.provider_status(provider)
    if not info["ready"]:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=info["problem"])
    ticket = oauth.make_ticket(user.id, provider)
    # Absolute URL on APP_BASE_URL so the cookie lands on the same host as the callback.
    return {"url": f"{oauth.base_url()}/api/v1/oauth/{provider}/begin?ticket={ticket}"}


@router.get("/{provider}/begin", include_in_schema=False)
async def begin(provider: str, ticket: str = "") -> RedirectResponse:
    try:
        oauth.get_provider(provider)
        user_id = oauth.redeem_ticket(ticket, provider)
        state, nonce = oauth.make_state(user_id, provider)
        url = oauth.authorize_url(provider, state)
    except OAuthError as exc:
        return _back(provider if provider in oauth.PROVIDERS else "integration", error=exc.message)
    logger.info("[OAuth] provider=%s user=%s status=started", provider, user_id)
    resp = RedirectResponse(url, status_code=status.HTTP_303_SEE_OTHER)
    resp.set_cookie(
        COOKIE_NAME,
        nonce,
        max_age=oauth.STATE_TTL_SECONDS,
        path=COOKIE_PATH,
        httponly=True,
        samesite="lax",  # sent on the provider's top-level redirect back to us
        secure=oauth.is_https(oauth.base_url()),
    )
    return resp


@router.get("/{provider}/callback", include_in_schema=False)
async def callback(provider: str, request: Request) -> RedirectResponse:
    if provider not in oauth.PROVIDERS:
        return _back("integration", error="Unknown provider")
    q = request.query_params
    if q.get("error"):
        cancelled = q.get("error") in ("access_denied", "user_denied")
        logger.info("[OAuth] provider=%s status=%s", provider, "cancelled" if cancelled else "provider_error")
        return _back(provider, error="You cancelled the sign-in." if cancelled else f"{oauth.PROVIDERS[provider].label} reported an error: {q.get('error')}")
    try:
        user_id = oauth.check_state(q.get("state") or "", provider, request.cookies.get(COOKIE_NAME))
        code = q.get("code") or ""
        if not code:
            raise OAuthError("The sign-in did not return a code. Start again from Settings.")
        await SAVERS[provider](UUID(user_id), code)
    except OAuthError as exc:
        logger.info("[OAuth] provider=%s status=failed", provider)
        return _back(provider, error=exc.message)
    except Exception:  # never show a stack trace page in the middle of a sign-in
        logger.exception("[OAuth] provider=%s status=error", provider)
        return _back(provider, error="Something went wrong while connecting. Try again.")
    logger.info("[OAuth] provider=%s user=%s status=connected", provider, user_id)
    return _back(provider)


# ------------------------------------------------------------------ saving


async def _upsert(db: AsyncSession, row: UserIntegration | None, user_id: UUID, provider: str, config: dict) -> None:
    if row is None:
        db.add(UserIntegration(user_id=user_id, provider=provider, config=config, enabled=True))
    else:
        row.config = config  # new dict so the JSON column is marked dirty
        row.enabled = True
        row.updated_at = datetime.now(UTC)
    await db.commit()


async def _save_slack(user_id: UUID, code: str) -> None:
    from integrations.slack_client import is_slack_webhook_url
    from services.notifier import PROVIDER, events_with_defaults, get_slack_integration

    found = await oauth.exchange_slack(code)
    if not is_slack_webhook_url(found["webhook_url"]):
        raise OAuthError("Slack returned an unexpected webhook address.")
    async with AsyncSessionLocal() as db:
        row = await get_slack_integration(db, user_id)
        previous = dict(row.config or {}) if row is not None else {}
        if previous.get("auth") == "oauth" and previous.get("access_token") != found["access_token"]:
            await oauth.revoke("slack", previous)
        config = {
            "webhook_url": found["webhook_url"],
            "events": events_with_defaults(previous.get("events")),
            "auth": "oauth",
            "channel": found.get("channel"),
            "team_name": found.get("team_name"),
            "access_token": found.get("access_token"),
        }
        await _upsert(db, row, user_id, PROVIDER, config)


async def _save_hubspot(user_id: UUID, code: str) -> None:
    from api.hubspot import _inspect_token
    from services.crm_sync import PROVIDER, get_hubspot_integration

    tokens = await oauth.exchange_hubspot(code)
    try:
        found = await _inspect_token(tokens["access_token"])
    except HTTPException as exc:
        raise OAuthError(str(exc.detail)) from None
    async with AsyncSessionLocal() as db:
        row = await get_hubspot_integration(db, user_id)
        previous = dict(row.config or {}) if row is not None else {}
        config = {
            "auth": "oauth",
            "access_token": tokens["access_token"],
            "refresh_token": tokens["refresh_token"],
            "expires_at": tokens["expires_at"],
            "hub_id": found.get("hub_id") or tokens.get("hub_id"),
            "ui_domain": found.get("ui_domain"),
            # OAuth grants every required scope or the install fails, so the requested list is accurate.
            "scopes": tokens.get("scopes") or found.get("scopes") or oauth.scopes_for("hubspot"),
            "pipeline_id": found.get("pipeline_id"),
            "pipeline_label": found.get("pipeline_label"),
            "stage_new": found.get("stage_new"),
            "stage_booked": found.get("stage_booked"),
            "stage_lost": found.get("stage_lost"),
            "stage_labels": found.get("stage_labels") or {},
            "create_deals": previous.get("create_deals", True),
            "log_notes": previous.get("log_notes", True),
        }
        await _upsert(db, row, user_id, PROVIDER, config)


async def _save_notion(user_id: UUID, code: str) -> None:
    from integrations.notion_client import NotionClient, NotionError
    from services.loss_export import reports_page
    from services.notion_playbooks import PROVIDER, get_notion_integration

    found = await oauth.exchange_notion(code)
    bot_name = None
    try:
        async with NotionClient(found["access_token"]) as client:
            info = await client.me()
        bot_name = info.get("bot_name")
        workspace = found.get("workspace_name") or info.get("workspace_name")
    except NotionError:
        workspace = found.get("workspace_name")
    async with AsyncSessionLocal() as db:
        row = await get_notion_integration(db, user_id)
        config = {
            "auth": "oauth",
            "access_token": found["access_token"],
            "refresh_token": found.get("refresh_token"),
            "workspace_name": workspace,
            "workspace_id": found.get("workspace_id"),
            "bot_name": bot_name,
        }
        # Reconnecting the same workspace keeps the chosen loss reports page.
        if row is not None and reports_page(row) and (row.config or {}).get("workspace_name") == workspace:
            config["reports_page"] = reports_page(row)
        await _upsert(db, row, user_id, PROVIDER, config)


SAVERS = {"slack": _save_slack, "hubspot": _save_hubspot, "notion": _save_notion}
