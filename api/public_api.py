"""Public REST API (Feature 23), a FastAPI sub-app mounted at /api/public.

Outside apps can read and prepare; only the user (in the console) can send.
There is no send, approve, delete or contact-export endpoint, and no response
contains an email address, phone number or LinkedIn URL.
"""

from __future__ import annotations

import logging
from typing import Any
from uuid import UUID

from fastapi import Depends, FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from starlette.exceptions import HTTPException as StarletteHTTPException

from database.connection import AsyncSessionLocal
from database.models import Campaign, Lead, PipelineRun
from orchestrator import runner
from orchestrator.runner import PipelineError
from services import a2a_adapter as adapter
from services.api_keys import ApiError, Principal, new_request_id, rate_limit_per_min, require_scope

logger = logging.getLogger(__name__)

DESCRIPTION = """
Read and prepare with Proscout from other apps.

**Authentication:** send `Authorization: Bearer psk_...` (or `X-API-Key: psk_...`).
Create keys in Proscout under Settings -> Developers. Each key has scopes.

**Safety:** this API can create leads, start the research and drafting pipeline,
and read statuses and drafts. It can never send an email or message, approve a
draft, or delete anything, and it never returns email addresses or phone numbers.

**Errors** use `{"error": {"code": "...", "message": "..."}}`. Every response has an
`X-Request-Id` header. Over the rate limit you get 429 with `Retry-After`.
"""

PIPELINE_ERROR_CODES = {400: "invalid_request", 404: "not_found", 409: "conflict", 429: "limit_reached"}

public_app = FastAPI(
    title="Proscout Public API",
    version="1.0.0",
    description=DESCRIPTION,
    docs_url="/docs",
    redoc_url=None,
    openapi_url="/openapi.json",
)


# ---------------------------------------------------------------- plumbing


def error_response(request: Request, status: int, code: str, message: str, headers: dict[str, str] | None = None) -> JSONResponse:
    response = JSONResponse({"error": {"code": code, "message": message}}, status_code=status, headers=headers or {})
    return response


@public_app.middleware("http")
async def request_id_and_log(request: Request, call_next: Any) -> Any:
    request_id = new_request_id()
    request.state.request_id = request_id
    request.state.key_prefix = None
    try:
        response = await call_next(request)
    except Exception:  # noqa: BLE001
        logger.exception("[PublicAPI] unhandled error")
        response = JSONResponse({"error": {"code": "internal", "message": "Something went wrong"}}, status_code=500)
    response.headers["X-Request-Id"] = request_id
    path = request.url.path
    if not path.endswith(("/docs", "/openapi.json")):
        logger.info("[PublicAPI] key=%s %s %s %s", request.state.key_prefix or "-", request.method, path, response.status_code)
    return response


@public_app.exception_handler(ApiError)
async def api_error_handler(request: Request, exc: ApiError) -> JSONResponse:
    return error_response(request, exc.status, exc.code, exc.message, exc.headers)


@public_app.exception_handler(RequestValidationError)
async def validation_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    first = exc.errors()[0] if exc.errors() else {}
    where = ".".join(str(part) for part in first.get("loc", ()) if part != "body")
    message = f"{where}: {first.get('msg')}" if where else str(first.get("msg") or "Invalid request")
    return error_response(request, 422, "invalid_request", message[:300])


@public_app.exception_handler(StarletteHTTPException)
async def http_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    code = {404: "not_found", 405: "method_not_allowed"}.get(exc.status_code, "error")
    return error_response(request, exc.status_code, code, str(exc.detail))


def pipeline_error(exc: PipelineError) -> ApiError:
    return ApiError(exc.status, PIPELINE_ERROR_CODES.get(exc.status, "error"), exc.message)


async def owned_lead(db: Any, principal: Principal, lead_id: UUID) -> Lead:
    lead = await db.scalar(select(Lead).where(Lead.id == lead_id, Lead.user_id == principal.user_id))
    if lead is None:
        raise ApiError(404, "not_found", "Lead not found")
    return lead


# ---------------------------------------------------------------- models (for the docs)


class LeadCreateBody(BaseModel):
    company_domain: str | None = Field(None, max_length=255, examples=["stripe.com"])
    company_name: str | None = Field(None, max_length=255, examples=["Stripe"])
    campaign_id: UUID | None = Field(None, description="Defaults to the key's default campaign")
    notes: str | None = Field(None, max_length=5000)


class PipelineBody(BaseModel):
    contact_confirmed: bool = Field(False, description="Skip the 'choose a contact' pause and use the current contact")


# ---------------------------------------------------------------- endpoints


@public_app.get("/v1/me", tags=["account"], summary="Who am I")
async def me(principal: Principal = Depends(require_scope(None))) -> dict[str, Any]:
    async with AsyncSessionLocal() as db:
        used = await runner.runs_today(db, principal.user_id)
    return {
        "key": {"name": principal.name, "prefix": principal.prefix, "scopes": principal.scopes},
        "rate_limit_per_min": rate_limit_per_min(),
        "pipeline": {"runs_today": used, "daily_cap": runner.daily_run_cap()},
    }


@public_app.get("/v1/campaigns", tags=["campaigns"], summary="List campaigns")
async def list_campaigns(principal: Principal = Depends(require_scope("leads:read"))) -> list[dict[str, Any]]:
    async with AsyncSessionLocal() as db:
        rows = (
            await db.scalars(
                select(Campaign).where(Campaign.user_id == principal.user_id).order_by(Campaign.created_at.desc())
            )
        ).all()
    return [{"id": str(c.id), "name": c.name, "status": c.status} for c in rows]


@public_app.post("/v1/leads", tags=["leads"], summary="Create a lead (or return the existing one)", status_code=201)
async def create_lead(
    body: LeadCreateBody, principal: Principal = Depends(require_scope("leads:write"))
) -> JSONResponse:
    campaign_id = body.campaign_id or principal.default_campaign_id
    async with AsyncSessionLocal() as db:
        lead, created = await adapter.create_or_find_lead(
            db,
            principal.user_id,
            company_domain=body.company_domain,
            company_name=body.company_name,
            campaign_id=campaign_id,
            notes=body.notes,
        )
        has_drafts = False if created else await adapter.lead_has_drafts(db, lead.id)
    return JSONResponse(
        {"created": created, "lead": adapter.lead_public(lead, has_drafts)}, status_code=201 if created else 200
    )


@public_app.get("/v1/leads", tags=["leads"], summary="List leads (newest first)")
async def list_leads(
    limit: int = Query(25, ge=1, le=100),
    cursor: str | None = Query(None, description="next_cursor from the previous page"),
    status: str | None = Query(None, max_length=50),
    campaign_id: UUID | None = None,
    principal: Principal = Depends(require_scope("leads:read")),
) -> dict[str, Any]:
    query = select(Lead, adapter.has_drafts_clause().label("has_drafts")).where(Lead.user_id == principal.user_id)
    if status:
        query = query.where(Lead.status == status)
    if campaign_id:
        query = query.where(Lead.campaign_id == campaign_id)
    if cursor:
        query = query.where(adapter.after_cursor(*adapter.decode_cursor(cursor)))
    query = query.order_by(Lead.created_at.desc(), Lead.id.desc()).limit(limit + 1)
    async with AsyncSessionLocal() as db:
        rows = (await db.execute(query)).all()
    page = rows[:limit]
    next_cursor = adapter.encode_cursor(page[-1][0].created_at, page[-1][0].id) if len(rows) > limit else None
    return {"data": [adapter.lead_public(lead, has) for lead, has in page], "next_cursor": next_cursor}


@public_app.get("/v1/leads/{lead_id}", tags=["leads"], summary="Get a lead and its latest pipeline run")
async def get_lead(lead_id: UUID, principal: Principal = Depends(require_scope("leads:read"))) -> dict[str, Any]:
    async with AsyncSessionLocal() as db:
        lead = await owned_lead(db, principal, lead_id)
        has_drafts = await adapter.lead_has_drafts(db, lead.id)
        run = await db.scalar(
            select(PipelineRun)
            .where(PipelineRun.lead_id == lead.id, PipelineRun.user_id == principal.user_id)
            .order_by(PipelineRun.created_at.desc())
            .limit(1)
        )
    latest = None
    if run is not None:
        latest = {
            key: value
            for key, value in adapter.run_public(run).items()
            if key in ("id", "trigger", "status", "summary", "error", "created_at", "finished_at")
        }
    return {**adapter.lead_public(lead, has_drafts), "latest_run": latest}


@public_app.post("/v1/leads/{lead_id}/pipeline", tags=["pipeline"], summary="Start the pipeline (research, contact, persona, drafts)", status_code=202)
async def start_pipeline(
    lead_id: UUID,
    body: PipelineBody | None = None,
    principal: Principal = Depends(require_scope("pipeline:run")),
) -> JSONResponse:
    body = body or PipelineBody()
    async with AsyncSessionLocal() as db:
        await owned_lead(db, principal, lead_id)
    try:
        run_id = await runner.start_run(principal.user_id, lead_id, "api", body.contact_confirmed)
    except PipelineError as exc:
        raise pipeline_error(exc) from exc
    async with AsyncSessionLocal() as db:
        await adapter.link_run(db, run_id, principal.key_id, "public_api")
    return JSONResponse({"run_id": str(run_id), "status": "queued"}, status_code=202)


@public_app.get("/v1/pipeline/runs/{run_id}", tags=["pipeline"], summary="Get a pipeline run")
async def get_run(run_id: UUID, principal: Principal = Depends(require_scope("pipeline:run"))) -> dict[str, Any]:
    async with AsyncSessionLocal() as db:
        run = await db.scalar(
            select(PipelineRun).where(PipelineRun.id == run_id, PipelineRun.user_id == principal.user_id)
        )
    if run is None:
        raise ApiError(404, "not_found", "Run not found")
    return adapter.run_public(run)


@public_app.get("/v1/leads/{lead_id}/drafts", tags=["drafts"], summary="Read the first-email drafts (read only)")
async def get_drafts(lead_id: UUID, principal: Principal = Depends(require_scope("drafts:read"))) -> dict[str, Any]:
    async with AsyncSessionLocal() as db:
        await owned_lead(db, principal, lead_id)
        drafts = await adapter.load_drafts(db, principal.user_id, lead_id)
    recommended = adapter.recommended_variant(drafts)
    return {
        "lead_id": str(lead_id),
        "recommended_variant": recommended,
        "drafts": [adapter.draft_public(m, recommended) for m in drafts],
        "note": "Drafts are read only here. Review, approve and send them in Proscout.",
    }
