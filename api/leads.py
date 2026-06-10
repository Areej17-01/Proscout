from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response, status
from sqlalchemy import exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from database.connection import get_db
from database.models import Campaign, Lead, LeadProfile, Message, User
from schemas.leads import (
    CSVImportResponse,
    CompanySearchRequest,
    CompanySearchResponse,
    LeadBulkCreate,
    LeadCreate,
    LeadListResponse,
    LeadResponse,
    LeadUpdate,
)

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
    return domain.strip("/") or None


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
    return select(
        Lead,
        campaign_name.label("campaign_name"),
        message_count.label("message_count"),
        has_profile.label("has_profile"),
        has_persona.label("has_persona"),
    ).where(Lead.user_id == user_id)


def to_response(
    lead: Lead,
    campaign_name: str | None,
    message_count: int | None,
    has_profile: bool,
    has_persona: bool,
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
    values["company_domain"] = normalized_domain(values.get("company_domain"))  # type: ignore[arg-type]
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

    await db.delete(lead)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
