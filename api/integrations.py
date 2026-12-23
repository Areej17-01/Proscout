"""Per-user integrations. Slack only for now: an incoming webhook the user pastes in.

The full webhook URL is a secret: it is stored but never returned or logged.
"""

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from api.leads import get_current_user
from database.connection import get_db
from database.models import User, UserIntegration
from integrations.slack_client import is_slack_webhook_url, mask_webhook, post_to_slack_detailed
from schemas.integrations import (
    SlackEvents,
    SlackIntegrationResponse,
    SlackIntegrationUpdate,
    SlackTestResponse,
)
from services.notifier import PROVIDER, events_with_defaults, get_slack_integration
from services.oauth import revoke

router = APIRouter(prefix="/api/v1/integrations", tags=["integrations"])

NOT_A_WEBHOOK = "That is not a Slack webhook URL"


def _response(row: UserIntegration | None) -> SlackIntegrationResponse:
    config = (row.config or {}) if row is not None else {}
    url = config.get("webhook_url")
    return SlackIntegrationResponse(
        connected=bool(row is not None and row.enabled and url),
        webhook_masked=mask_webhook(url),
        events=SlackEvents(**events_with_defaults(config.get("events"))),
        via_oauth=config.get("auth") == "oauth",
        channel=config.get("channel"),
        team_name=config.get("team_name"),
    )


@router.get("/slack", response_model=SlackIntegrationResponse)
async def get_slack(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> SlackIntegrationResponse:
    return _response(await get_slack_integration(db, user.id))


@router.put("/slack", response_model=SlackIntegrationResponse)
async def put_slack(
    payload: SlackIntegrationUpdate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> SlackIntegrationResponse:
    row = await get_slack_integration(db, user.id)
    config = dict(row.config or {}) if row is not None else {}

    if payload.webhook_url is not None:
        url = payload.webhook_url.strip()
        if not is_slack_webhook_url(url):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=NOT_A_WEBHOOK)
        config["webhook_url"] = url
        for key in ("auth", "channel", "team_name", "access_token"):  # a pasted URL replaces a sign-in
            config.pop(key, None)
    elif not config.get("webhook_url"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=NOT_A_WEBHOOK)

    events = events_with_defaults(config.get("events"))
    if payload.events is not None:
        events.update({k: v for k, v in payload.events.model_dump().items() if v is not None})
    config["events"] = events

    if row is None:
        row = UserIntegration(user_id=user.id, provider=PROVIDER, config=config, enabled=True)
        db.add(row)
    else:
        row.config = config  # new dict so the JSON column is marked dirty
        row.enabled = True
        row.updated_at = datetime.now(UTC)
    await db.commit()
    return _response(row)


@router.post("/slack/test", response_model=SlackTestResponse)
async def test_slack(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> SlackTestResponse:
    row = await get_slack_integration(db, user.id)
    url = (row.config or {}).get("webhook_url") if row is not None else None
    if not url:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Slack is not connected")
    text = "Proscout is connected"
    blocks = [
        {"type": "header", "text": {"type": "plain_text", "text": text}},
        {"type": "context", "elements": [{"type": "mrkdwn", "text": "Pipeline alerts will appear in this channel."}]},
    ]
    ok, error = await post_to_slack_detailed(url, text, blocks)
    return SlackTestResponse(ok=ok, error=error)


@router.delete("/slack", status_code=status.HTTP_204_NO_CONTENT)
async def delete_slack(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Response:
    row = await get_slack_integration(db, user.id)
    if row is not None:
        await revoke("slack", dict(row.config or {}))  # one-click connections are revoked at Slack too
        await db.delete(row)
        await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
