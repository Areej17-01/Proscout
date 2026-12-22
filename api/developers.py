"""Settings -> Developers (Feature 23): API keys, webhook endpoints, A2A info.

Clerk-authenticated (the console's own API). Full keys and webhook secrets are
returned exactly once: in the create (or rotate) response.
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from api.a2a import SKILL, agent_card, base_url
from api.leads import get_current_user
from database.connection import AsyncSessionLocal
from database.models import Campaign, Lead, PipelineRun, User
from services import a2a_adapter as adapter
from services import webhooks
from services.api_keys import SCOPES, ApiError, ApiKey, ApiRunLink, create_key, is_active, key_public, revoke_key
from services.webhooks import WebhookDelivery, WebhookEndpoint, WebhookError

router = APIRouter(prefix="/api/v1/developer", tags=["developers"])

LOCAL_HOSTS = ("localhost", "127.0.0.1", "0.0.0.0", "[::1]")


def http_error(exc: ApiError | WebhookError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=exc.message)


# ---------------------------------------------------------------- overview


@router.get("/overview")
async def overview(user: User = Depends(get_current_user)) -> dict[str, Any]:
    base = base_url()
    async with AsyncSessionLocal() as db:
        keys = (await db.scalars(select(ApiKey).where(ApiKey.user_id == user.id))).all()
        endpoints = int(
            await db.scalar(select(func.count(WebhookEndpoint.id)).where(WebhookEndpoint.user_id == user.id)) or 0
        )
    host = base.split("://", 1)[-1].split("/", 1)[0].split(":")[0].lower()
    return {
        "base_url": base,
        "base_url_is_local": host in LOCAL_HOSTS or host.endswith(".local") or base.startswith("http://"),
        "key_count": sum(1 for k in keys if is_active(k)),
        "endpoint_count": endpoints,
        "max_endpoints": webhooks.max_endpoints(),
        "delivery_enabled": webhooks.delivery_enabled(),
        "scopes": [{"scope": s, "description": d} for s, d in SCOPES.items()],
    }


# ---------------------------------------------------------------- API keys


class KeyCreate(BaseModel):
    name: str = Field(..., max_length=100)
    scopes: list[str]
    default_campaign_id: UUID | None = None
    expires_in_days: int | None = None


@router.get("/keys")
async def list_keys(user: User = Depends(get_current_user)) -> list[dict[str, Any]]:
    async with AsyncSessionLocal() as db:
        rows = (
            await db.execute(
                select(ApiKey, Campaign.name)
                .outerjoin(Campaign, Campaign.id == ApiKey.default_campaign_id)
                .where(ApiKey.user_id == user.id)
                .order_by(ApiKey.revoked_at.is_not(None), ApiKey.created_at.desc())
            )
        ).all()
    return [key_public(row, name) for row, name in rows]


@router.post("/keys", status_code=201)
async def new_key(payload: KeyCreate, user: User = Depends(get_current_user)) -> dict[str, Any]:
    try:
        row, full = await create_key(
            user.id, payload.name, payload.scopes, payload.default_campaign_id, payload.expires_in_days
        )
    except ApiError as exc:
        raise http_error(exc) from exc
    return {**key_public(row), "key": full, "warning": "You will not see this again"}


@router.delete("/keys/{key_id}")
async def delete_key(key_id: UUID, user: User = Depends(get_current_user)) -> dict[str, Any]:
    """Revoke (the row stays so past runs keep their key name)."""
    try:
        row = await revoke_key(user.id, key_id)
    except ApiError as exc:
        raise http_error(exc) from exc
    return key_public(row)


# ---------------------------------------------------------------- webhooks


class EndpointCreate(BaseModel):
    url: str = Field(..., max_length=2000)
    events: list[str]
    description: str | None = Field(None, max_length=200)
    include_contact_details: bool = False


class EndpointPatch(BaseModel):
    enabled: bool | None = None
    events: list[str] | None = None
    description: str | None = Field(None, max_length=200)
    include_contact_details: bool | None = None
    url: str | None = Field(None, max_length=2000)


async def owned_endpoint(db: Any, user_id: UUID, endpoint_id: UUID) -> WebhookEndpoint:
    endpoint = await db.scalar(
        select(WebhookEndpoint).where(WebhookEndpoint.id == endpoint_id, WebhookEndpoint.user_id == user_id)
    )
    if endpoint is None:
        raise HTTPException(status_code=404, detail="Endpoint not found")
    return endpoint


@router.get("/webhooks")
async def list_endpoints(user: User = Depends(get_current_user)) -> list[dict[str, Any]]:
    async with AsyncSessionLocal() as db:
        rows = (
            await db.scalars(
                select(WebhookEndpoint).where(WebhookEndpoint.user_id == user.id).order_by(WebhookEndpoint.created_at)
            )
        ).all()
    return [webhooks.endpoint_public(row) for row in rows]


@router.post("/webhooks", status_code=201)
async def create_endpoint(payload: EndpointCreate, user: User = Depends(get_current_user)) -> dict[str, Any]:
    try:
        events = webhooks.clean_events(payload.events)
        checked = await webhooks.validate_webhook_url(payload.url)
    except WebhookError as exc:
        raise http_error(exc) from exc
    async with AsyncSessionLocal() as db:
        count = int(
            await db.scalar(select(func.count(WebhookEndpoint.id)).where(WebhookEndpoint.user_id == user.id)) or 0
        )
        if count >= webhooks.max_endpoints():
            raise HTTPException(status_code=409, detail=f"You can add up to {webhooks.max_endpoints()} endpoints")
        secret = webhooks.new_secret()
        endpoint = WebhookEndpoint(
            user_id=user.id,
            url=checked["url"],
            description=(payload.description or "").strip() or None,
            secret=secret,
            events=events,
            include_contact_details=payload.include_contact_details,
            enabled=True,
            failure_streak=0,
        )
        db.add(endpoint)
        await db.commit()
        await db.refresh(endpoint)
    return {**webhooks.endpoint_public(endpoint), "secret": secret, "warning": "You will not see this secret again"}


@router.patch("/webhooks/{endpoint_id}")
async def update_endpoint(
    endpoint_id: UUID, payload: EndpointPatch, user: User = Depends(get_current_user)
) -> dict[str, Any]:
    fields = payload.model_dump(exclude_unset=True)
    try:
        events = webhooks.clean_events(fields["events"]) if "events" in fields else None
        checked = await webhooks.validate_webhook_url(fields["url"]) if fields.get("url") else None
    except WebhookError as exc:
        raise http_error(exc) from exc
    async with AsyncSessionLocal() as db:
        endpoint = await owned_endpoint(db, user.id, endpoint_id)
        if events is not None:
            endpoint.events = events
        if checked is not None:
            endpoint.url = checked["url"]
        if "description" in fields:
            endpoint.description = (fields["description"] or "").strip() or None
        if fields.get("include_contact_details") is not None:
            endpoint.include_contact_details = bool(fields["include_contact_details"])
        if fields.get("enabled") is not None:
            if fields["enabled"] and not endpoint.enabled:
                endpoint.disabled_reason = None
                endpoint.failure_streak = 0
            elif not fields["enabled"] and endpoint.enabled:
                endpoint.disabled_reason = "Disabled by you"
            endpoint.enabled = bool(fields["enabled"])
        await db.commit()
        await db.refresh(endpoint)
    return webhooks.endpoint_public(endpoint)


@router.delete("/webhooks/{endpoint_id}", status_code=204)
async def delete_endpoint(endpoint_id: UUID, user: User = Depends(get_current_user)) -> Response:
    async with AsyncSessionLocal() as db:
        endpoint = await owned_endpoint(db, user.id, endpoint_id)
        await db.delete(endpoint)
        await db.commit()
    return Response(status_code=204)


@router.post("/webhooks/{endpoint_id}/test")
async def test_endpoint(endpoint_id: UUID, user: User = Depends(get_current_user)) -> dict[str, Any]:
    """Create a webhook.test delivery and send it now (no retries)."""
    async with AsyncSessionLocal() as db:
        endpoint = await owned_endpoint(db, user.id, endpoint_id)
        if not endpoint.enabled:
            raise HTTPException(status_code=409, detail="Enable the endpoint before sending a test")
        event_id = uuid.uuid4()
        delivery = WebhookDelivery(
            endpoint_id=endpoint.id,
            event_id=event_id,
            event_type="webhook.test",
            payload=webhooks.envelope(event_id, "webhook.test", dict(webhooks.SAMPLE_DATA["webhook.test"])),
            status="pending",
            attempts=0,
            next_attempt_at=webhooks.utc_now() + timedelta(minutes=10),  # keep the loop away; sent inline
        )
        db.add(delivery)
        await db.commit()
        delivery_id = delivery.id
    result = await webhooks.deliver(delivery_id, retry_on_failure=False)
    return {"delivery_id": str(delivery_id), "status_code": result["status_code"], "ms": result["ms"], "error": result["error"]}


@router.post("/webhooks/{endpoint_id}/rotate-secret")
async def rotate_secret(endpoint_id: UUID, user: User = Depends(get_current_user)) -> dict[str, Any]:
    async with AsyncSessionLocal() as db:
        endpoint = await owned_endpoint(db, user.id, endpoint_id)
        secret = webhooks.new_secret()
        endpoint.secret = secret
        await db.commit()
    return {"id": str(endpoint_id), "secret": secret, "warning": "You will not see this secret again"}


@router.get("/webhooks/{endpoint_id}/deliveries")
async def list_deliveries(
    endpoint_id: UUID, limit: int = Query(50, ge=1, le=200), user: User = Depends(get_current_user)
) -> list[dict[str, Any]]:
    async with AsyncSessionLocal() as db:
        await owned_endpoint(db, user.id, endpoint_id)
        rows = (
            await db.scalars(
                select(WebhookDelivery)
                .where(WebhookDelivery.endpoint_id == endpoint_id)
                .order_by(WebhookDelivery.created_at.desc())
                .limit(limit)
            )
        ).all()
    return [webhooks.delivery_public(row) for row in rows]


@router.post("/webhooks/deliveries/{delivery_id}/retry")
async def retry_delivery(delivery_id: UUID, user: User = Depends(get_current_user)) -> dict[str, Any]:
    """Send again now. A failure follows the normal retry schedule."""
    async with AsyncSessionLocal() as db:
        delivery = await db.scalar(
            select(WebhookDelivery)
            .join(WebhookEndpoint, WebhookEndpoint.id == WebhookDelivery.endpoint_id)
            .where(WebhookDelivery.id == delivery_id, WebhookEndpoint.user_id == user.id)
        )
        if delivery is None:
            raise HTTPException(status_code=404, detail="Delivery not found")
        if delivery.status == "success":
            raise HTTPException(status_code=409, detail="This delivery already succeeded")
        endpoint = await db.get(WebhookEndpoint, delivery.endpoint_id)
        if endpoint is None or not endpoint.enabled:
            raise HTTPException(status_code=409, detail="Enable the endpoint before retrying")
        delivery.status = "pending"
        delivery.next_attempt_at = webhooks.utc_now() + webhooks.LEASE
        if int(delivery.attempts or 0) >= webhooks.MAX_ATTEMPTS:
            delivery.attempts = webhooks.MAX_ATTEMPTS - 1  # one more try, then abandoned again on failure
        await db.commit()
    result = await webhooks.deliver(delivery_id)
    return {"delivery_id": str(delivery_id), **{k: result.get(k) for k in ("status_code", "ms", "error", "status")}}


@router.get("/webhook-events")
async def webhook_events(user: User = Depends(get_current_user)) -> list[dict[str, Any]]:
    return webhooks.event_catalog()


# ---------------------------------------------------------------- A2A


@router.get("/a2a")
async def a2a_info(user: User = Depends(get_current_user)) -> dict[str, Any]:
    base = base_url()
    async with AsyncSessionLocal() as db:
        rows = (
            await db.execute(
                select(PipelineRun, Lead.company_name, ApiKey.name)
                .join(ApiRunLink, ApiRunLink.run_id == PipelineRun.id)
                .outerjoin(Lead, Lead.id == PipelineRun.lead_id)
                .outerjoin(ApiKey, ApiKey.id == ApiRunLink.api_key_id)
                .where(PipelineRun.user_id == user.id, ApiRunLink.source == "a2a", PipelineRun.parent_run_id.is_(None))
                .order_by(PipelineRun.created_at.desc())
                .limit(20)
            )
        ).all()
        tasks = []
        for root, company, key_name in rows:
            latest = (await adapter.run_chain(db, root))[-1]
            tasks.append(
                {
                    "task_id": str(root.id),
                    "company": company,
                    "state": adapter.map_state(latest.status),
                    "created_at": root.created_at.isoformat() if root.created_at else None,
                    "key_name": key_name,
                }
            )
    return {
        "card_url": f"{base}/.well-known/agent-card.json",
        "endpoint_url": f"{base}/a2a",
        "version": adapter.PROTOCOL_VERSION,
        "skill": SKILL,
        "card": agent_card(),
        "recent_tasks": tasks,
    }


@router.get("/run-sources")
async def run_sources(user: User = Depends(get_current_user)) -> dict[str, str]:
    """run_id -> public_api|a2a for the console's run chips (last 200 linked runs)."""
    async with AsyncSessionLocal() as db:
        rows = (
            await db.execute(
                select(ApiRunLink.run_id, ApiRunLink.source)
                .join(PipelineRun, PipelineRun.id == ApiRunLink.run_id)
                .where(PipelineRun.user_id == user.id)
                .order_by(ApiRunLink.created_at.desc())
                .limit(200)
            )
        ).all()
    return {str(run_id): source for run_id, source in rows}

