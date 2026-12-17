import asyncio
import os
from datetime import UTC, datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response, status
from sqlalchemy import exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from agents.lead_researcher import research_lead as run_lead_research
from agents.persona_builder import build_persona as run_persona_builder
from agents.persona_builder import clear_persona_cache
from database.connection import get_db
from database.models import AgentRun, Campaign, Lead, LeadProfile, Message, User
from integrations.llm_client import LLMError
from schemas.leads import (
    AgentRunResponse,
    CSVImportResponse,
    CompanySearchRequest,
    CompanySearchResponse,
    LeadBulkCreate,
    LeadCreate,
    LeadListResponse,
    LeadProfileResponse,
    LeadResponse,
    LeadUpdate,
    PersonaBuildResponse,
    PersonaCacheClearResponse,
    PersonaResponse,
    ResearchLeadResponse,
)
from services.memory_service import purge_lead_vectors

router = APIRouter(prefix="/api/v1/leads", tags=["leads"])


async def get_current_user(
    clerk_id: Annotated[str, Header(alias="clerk-id")],
    db: AsyncSession = Depends(get_db),
) -> User:
    user = await db.scalar(select(User).where(User.clerk_id == clerk_id))
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    return user


def clean_string(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


def lead_payload(payload: LeadCreate | LeadUpdate) -> dict[str, object]:
    values = payload.model_dump(exclude_unset=True)
    return {key: clean_string(value) if isinstance(value, str) else value for key, value in values.items()}


def normalized_domain(value: str | None) -> str | None:
    if not value:
        return None
    domain = value.strip().lower()
    domain = domain.removeprefix("https://").removeprefix("http://").removeprefix("www.")
    domain = domain.split("/")[0]
    return domain.strip("/") or None


def backfill_company_name(values: dict[str, object]) -> None:
    """The user only supplies a domain or a name. Agents fill in the real
    company name later, but the column is NOT NULL — so seed it from the domain
    when a name was not provided."""
    name = values.get("company_name")
    if not (isinstance(name, str) and name.strip()):
        values["company_name"] = values.get("company_domain") or "Unknown company"


async def ensure_campaign_belongs_to_user(
    db: AsyncSession,
    user_id: UUID,
    campaign_id: UUID | None,
) -> None:
    if campaign_id is None:
        return
    found = await db.scalar(
        select(Campaign.id).where(Campaign.id == campaign_id, Campaign.user_id == user_id)
    )
    if found is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Campaign not found")


def lead_response_select(user_id: UUID):
    campaign_name = (
        select(Campaign.name)
        .where(Campaign.id == Lead.campaign_id, Campaign.user_id == user_id)
        .correlate(Lead)
        .scalar_subquery()
    )
    message_count = (
        select(func.count(Message.id))
        .where(Message.lead_id == Lead.id, Message.user_id == user_id)
        .correlate(Lead)
        .scalar_subquery()
    )
    has_profile = exists().where(LeadProfile.lead_id == Lead.id)
    has_persona = exists().where(
        LeadProfile.lead_id == Lead.id,
        LeadProfile.persona_profile.is_not(None),
    )
    persona_profile = (
        select(LeadProfile.persona_profile)
        .where(LeadProfile.lead_id == Lead.id)
        .correlate(Lead)
        .scalar_subquery()
    )
    return select(
        Lead,
        campaign_name.label("campaign_name"),
        message_count.label("message_count"),
        has_profile.label("has_profile"),
        has_persona.label("has_persona"),
        persona_profile.label("persona_profile"),
    ).where(Lead.user_id == user_id)


def persona_overall_fit(persona_profile: Any) -> int | None:
    if not isinstance(persona_profile, dict):
        return None
    score = persona_profile.get("persona_score")
    if not isinstance(score, dict):
        return None
    value = score.get("overall_fit")
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def to_response(
    lead: Lead,
    campaign_name: str | None,
    message_count: int | None,
    has_profile: bool,
    has_persona: bool,
    persona_profile: Any = None,
) -> LeadResponse:
    return LeadResponse(
        id=lead.id,
        company_name=lead.company_name,
        company_domain=lead.company_domain,
        company_size=lead.company_size,
        industry=lead.industry,
        country=lead.country,
        campaign_id=lead.campaign_id,
        campaign_name=campaign_name,
        contact_name=lead.contact_name,
        contact_title=lead.contact_title,
        contact_email=lead.contact_email,
        contact_linkedin=lead.contact_linkedin,
        status=lead.status,
        signal_type=lead.signal_type,
        signal_strength=lead.signal_strength,
        notes=lead.notes,
        has_profile=bool(has_profile),
        has_persona=bool(has_persona),
        persona_overall_fit=persona_overall_fit(persona_profile),
        message_count=message_count or 0,
        created_at=lead.created_at,
        updated_at=lead.updated_at,
    )


async def get_lead_response(db: AsyncSession, user_id: UUID, lead_id: UUID) -> LeadResponse:
    result = await db.execute(lead_response_select(user_id).where(Lead.id == lead_id))
    row = result.one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lead not found")
    return to_response(*row)


async def reset_research_status(db: AsyncSession, user_id: UUID, lead_id: UUID) -> None:
    lead = await db.scalar(select(Lead).where(Lead.id == lead_id, Lead.user_id == user_id))
    if lead is None:
        return
    if lead.status == "researching":
        lead.status = "new"
        lead.updated_at = datetime.now(UTC)
        await db.commit()


def lead_research_timeout_seconds() -> int:
    raw_timeout = os.getenv("LEAD_RESEARCH_TIMEOUT_SECONDS", "90")
    try:
        timeout = int(raw_timeout)
    except ValueError:
        return 90
    return max(timeout, 30)


async def record_research_timeout(
    db: AsyncSession,
    user_id: UUID,
    lead_id: UUID,
    timeout_seconds: int,
) -> None:
    db.add(
        AgentRun(
            user_id=user_id,
            lead_id=lead_id,
            agent_name="lead_researcher",
            status="failed",
            input={"domain": None},
            output=None,
            error=f"Research timed out after {timeout_seconds} seconds",
            tokens_used=0,
            duration_ms=timeout_seconds * 1000,
        )
    )
    await db.commit()


def lead_filters(
    user_id: UUID,
    campaign_id: UUID | None,
    lead_status: str | None,
    signal_strength: str | None,
    search: str | None,
):
    conditions = [Lead.user_id == user_id]
    if campaign_id:
        conditions.append(Lead.campaign_id == campaign_id)
    if lead_status:
        conditions.append(Lead.status == lead_status)
    if signal_strength:
        conditions.append(Lead.signal_strength == signal_strength)
    if search and search.strip():
        pattern = f"%{search.strip()}%"
        conditions.append(
            or_(
                Lead.company_name.ilike(pattern),
                Lead.company_domain.ilike(pattern),
                Lead.contact_name.ilike(pattern),
                Lead.contact_email.ilike(pattern),
            )
        )
    return conditions


@router.get("", response_model=LeadListResponse)
async def list_leads(
    campaign_id: UUID | None = None,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    signal_strength: str | None = None,
    search: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> LeadListResponse:
    conditions = lead_filters(user.id, campaign_id, status_filter, signal_strength, search)

    total = await db.scalar(select(func.count()).select_from(Lead).where(*conditions))
    result = await db.execute(
        lead_response_select(user.id)
        .where(*conditions)
        .order_by(Lead.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    return LeadListResponse(
        items=[to_response(*row) for row in result.all()],
        total=total or 0,
    )


@router.post("", response_model=LeadResponse, status_code=status.HTTP_201_CREATED)
async def create_lead(
    payload: LeadCreate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> LeadResponse:
    await ensure_campaign_belongs_to_user(db, user.id, payload.campaign_id)
    values = lead_payload(payload)
    domain = normalized_domain(values.get("company_domain"))  # type: ignore[arg-type]
    values["company_domain"] = domain
    if domain:
        existing = await db.scalar(
            select(Lead.id).where(
                Lead.user_id == user.id,
                func.lower(Lead.company_domain) == domain,
            )
        )
        if existing is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This domain is already in your pipeline",
            )
    backfill_company_name(values)
    lead = Lead(user_id=user.id, status="new", **values)
    db.add(lead)
    await db.flush()
    lead_id = lead.id
    await db.commit()
    return await get_lead_response(db, user.id, lead_id)


@router.post("/bulk", response_model=CSVImportResponse)
async def bulk_create_leads(
    payload: LeadBulkCreate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> CSVImportResponse:
    imported = 0
    skipped = 0
    errors: list[str] = []

    campaign_ids = {lead.campaign_id for lead in payload.leads if lead.campaign_id is not None}
    allowed_campaign_ids: set[UUID] = set()
    if campaign_ids:
        result = await db.execute(
            select(Campaign.id).where(Campaign.user_id == user.id, Campaign.id.in_(campaign_ids))
        )
        allowed_campaign_ids = set(result.scalars().all())

    requested_domains = {
        normalized_domain(lead.company_domain)
        for lead in payload.leads
        if normalized_domain(lead.company_domain)
    }
    existing_domains: set[str] = set()
    if requested_domains:
        result = await db.execute(
            select(func.lower(Lead.company_domain)).where(
                Lead.user_id == user.id,
                func.lower(Lead.company_domain).in_(requested_domains),
            )
        )
        existing_domains = set(result.scalars().all())

    seen_domains: set[str] = set()
    for index, item in enumerate(payload.leads, start=1):
        if item.campaign_id is not None and item.campaign_id not in allowed_campaign_ids:
            skipped += 1
            errors.append(f"Row {index}: campaign not found")
            continue

        values = lead_payload(item)
        domain = normalized_domain(values.get("company_domain"))  # type: ignore[arg-type]
        if domain and (domain in existing_domains or domain in seen_domains):
            skipped += 1
            continue

        values["company_domain"] = domain
        backfill_company_name(values)
        db.add(Lead(user_id=user.id, status="new", **values))
        imported += 1
        if domain:
            seen_domains.add(domain)

    await db.commit()
    return CSVImportResponse(imported=imported, skipped=skipped, errors=errors)


@router.post("/search-company", response_model=CompanySearchResponse)
async def search_company(
    payload: CompanySearchRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> CompanySearchResponse:
    query = payload.query.strip()
    if not query:
        return CompanySearchResponse(existing=None)

    pattern = f"%{query}%"
    result = await db.execute(
        lead_response_select(user.id)
        .where(or_(Lead.company_name.ilike(pattern), Lead.company_domain.ilike(pattern)))
        .order_by(Lead.created_at.desc())
        .limit(1)
    )
    row = result.one_or_none()
    return CompanySearchResponse(existing=to_response(*row) if row else None)


@router.post("/{lead_id}/research", response_model=ResearchLeadResponse)
async def research_lead(
    lead_id: UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ResearchLeadResponse:
    lead = await db.scalar(select(Lead).where(Lead.id == lead_id, Lead.user_id == user.id))
    if lead is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lead not found")
    if lead.status == "researching":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Already being researched",
        )

    target = lead.company_domain or lead.company_name or "this lead"
    lead.status = "researching"
    lead.updated_at = datetime.now(UTC)
    await db.commit()

    environment = os.getenv("ENVIRONMENT", "development").strip().lower()
    if environment == "production":
        from workers.research_tasks import research_lead_task

        research_lead_task.delay(str(lead.id), str(user.id))
        return ResearchLeadResponse(
            status="started",
            lead_id=lead.id,
            message=f"Research started for {target}",
        )

    timeout_seconds = lead_research_timeout_seconds()
    try:
        profile = await asyncio.wait_for(
            run_lead_research(str(lead.id), str(user.id)),
            timeout=timeout_seconds,
        )
    except TimeoutError as exc:
        await reset_research_status(db, user.id, lead.id)
        await record_research_timeout(db, user.id, lead.id, timeout_seconds)
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail=f"Research timed out after {timeout_seconds} seconds",
        ) from exc
    except ValueError as exc:
        await reset_research_status(db, user.id, lead.id)
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except RuntimeError as exc:
        await reset_research_status(db, user.id, lead.id)
        if isinstance(exc, LLMError):
            code = (
                status.HTTP_429_TOO_MANY_REQUESTS
                if exc.rate_limited
                else status.HTTP_503_SERVICE_UNAVAILABLE
            )
            raise HTTPException(status_code=code, detail=str(exc)) from exc
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Lead research failed",
        ) from exc
    except Exception as exc:
        await reset_research_status(db, user.id, lead.id)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Lead research failed",
        ) from exc

    return ResearchLeadResponse(
        status="completed",
        lead_id=lead.id,
        message=f"Research completed for {profile.get('domain') or target}",
        profile=profile,
    )


@router.post("/{lead_id}/persona", response_model=PersonaBuildResponse)
async def build_lead_persona(
    lead_id: UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> PersonaBuildResponse:
    lead = await db.scalar(select(Lead).where(Lead.id == lead_id, Lead.user_id == user.id))
    if lead is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lead not found")

    profile = await db.scalar(select(LeadProfile).where(LeadProfile.lead_id == lead.id))
    if profile is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Research this lead first before building a persona",
        )

    if not lead.contact_name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No contact found for this lead. Lead Researcher must find a contact first.",
        )

    try:
        persona = await run_persona_builder(str(lead.id), str(user.id))
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except RuntimeError as exc:
        if isinstance(exc, LLMError):
            code = (
                status.HTTP_429_TOO_MANY_REQUESTS
                if exc.rate_limited
                else status.HTTP_503_SERVICE_UNAVAILABLE
            )
            raise HTTPException(status_code=code, detail=str(exc)) from exc
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Persona build failed",
        ) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Persona build failed: {exc}",
        ) from exc

    return PersonaBuildResponse(
        status="completed",
        lead_id=lead.id,
        persona=persona,
        message=f"Persona built for {lead.contact_name} at {lead.company_name}",
    )


@router.get("/{lead_id}/persona", response_model=PersonaResponse)
async def get_lead_persona(
    lead_id: UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> PersonaResponse:
    result = await db.execute(
        select(Lead, LeadProfile)
        .join(LeadProfile, LeadProfile.lead_id == Lead.id)
        .where(Lead.id == lead_id, Lead.user_id == user.id)
    )
    row = result.one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Persona not found")

    lead, profile = row
    persona = profile.persona_profile if isinstance(profile.persona_profile, dict) else None
    if persona is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Persona not found")

    return PersonaResponse(
        persona=persona,
        built_at=persona.get("built_at") or profile.cached_at,
        contact_name=lead.contact_name,
        contact_title=lead.contact_title,
    )


@router.delete("/{lead_id}/persona/cache", response_model=PersonaCacheClearResponse)
async def clear_lead_persona_cache(
    lead_id: UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> PersonaCacheClearResponse:
    lead = await db.scalar(select(Lead.id).where(Lead.id == lead_id, Lead.user_id == user.id))
    if lead is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lead not found")

    await clear_persona_cache(str(lead_id))
    return PersonaCacheClearResponse(status="cleared")


@router.get("/{lead_id}/profile", response_model=LeadProfileResponse)
async def get_lead_profile(
    lead_id: UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> LeadProfileResponse:
    result = await db.execute(
        select(LeadProfile)
        .join(Lead, Lead.id == LeadProfile.lead_id)
        .where(LeadProfile.lead_id == lead_id, Lead.user_id == user.id)
    )
    profile = result.scalar_one_or_none()
    if profile is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lead profile not found")

    lead = await get_lead_response(db, user.id, lead_id)
    return LeadProfileResponse(
        id=profile.id,
        lead_id=profile.lead_id,
        raw_enrichment=profile.raw_enrichment,
        persona_profile=profile.persona_profile,
        tech_stack=profile.tech_stack,
        pain_signals=profile.pain_signals,
        cached_at=profile.cached_at,
        lead=lead,
    )


@router.get("/{lead_id}/agent-runs", response_model=list[AgentRunResponse])
async def get_lead_agent_runs(
    lead_id: UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[AgentRunResponse]:
    lead_exists = await db.scalar(select(Lead.id).where(Lead.id == lead_id, Lead.user_id == user.id))
    if lead_exists is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lead not found")

    result = await db.execute(
        select(AgentRun)
        .where(AgentRun.lead_id == lead_id, AgentRun.user_id == user.id)
        .order_by(AgentRun.created_at.desc())
    )
    return [
        AgentRunResponse(
            id=run.id,
            agent_name=run.agent_name,
            status=run.status,
            input=run.input,
            output=run.output,
            error=run.error,
            tokens_used=run.tokens_used,
            duration_ms=run.duration_ms,
            created_at=run.created_at,
        )
        for run in result.scalars().all()
    ]


@router.get("/{lead_id}", response_model=LeadResponse)
async def get_lead(
    lead_id: UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> LeadResponse:
    return await get_lead_response(db, user.id, lead_id)


@router.patch("/{lead_id}", response_model=LeadResponse)
async def update_lead(
    lead_id: UUID,
    payload: LeadUpdate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> LeadResponse:
    lead = await db.scalar(select(Lead).where(Lead.id == lead_id, Lead.user_id == user.id))
    if lead is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lead not found")

    values = lead_payload(payload)
    if "campaign_id" in values:
        await ensure_campaign_belongs_to_user(db, user.id, values["campaign_id"])  # type: ignore[arg-type]
    if "company_domain" in values:
        values["company_domain"] = normalized_domain(values.get("company_domain"))  # type: ignore[arg-type]

    for field, value in values.items():
        setattr(lead, field, value)
    lead.updated_at = datetime.now(UTC)

    await db.commit()
    return await get_lead_response(db, user.id, lead.id)


@router.delete("/{lead_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_lead(
    lead_id: UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Response:
    lead = await db.scalar(select(Lead).where(Lead.id == lead_id, Lead.user_id == user.id))
    if lead is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lead not found")

    await purge_lead_vectors(user.id, lead.id)
    await db.delete(lead)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
