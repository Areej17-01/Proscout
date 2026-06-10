from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Response, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy import distinct, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from database.connection import get_db
from database.models import Campaign, Lead, Message, User
from schemas.campaigns import CampaignCreate, CampaignResponse, CampaignUpdate

router = APIRouter(prefix="/api/v1/campaigns", tags=["campaigns"])

OUTREACH_SENT_STATUSES = {"sent", "delivered", "opened", "clicked", "replied"}
TERMINAL_LEAD_STATUSES = {"meeting_booked", "lost"}


async def get_current_user(
    clerk_id: Annotated[str, Header(alias="clerk-id")],
    clerk_email: Annotated[str | None, Header(alias="clerk-email")] = None,
    clerk_name: Annotated[str | None, Header(alias="clerk-name")] = None,
    db: AsyncSession = Depends(get_db),
) -> User:
    user = await db.scalar(select(User).where(User.clerk_id == clerk_id))
    if user is not None:
        changed = False
        if clerk_email and user.email != clerk_email:
            user.email = clerk_email
            changed = True
        if clerk_name and user.full_name != clerk_name:
            user.full_name = clerk_name
            changed = True
        if changed:
            await db.commit()
            await db.refresh(user)
        return user

    if not clerk_email:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Clerk email missing",
        )

    user = await db.scalar(select(User).where(User.email == clerk_email))
    if user is not None:
        user.clerk_id = clerk_id
        if clerk_name:
            user.full_name = clerk_name
        await db.commit()
        await db.refresh(user)
        return user

    user = User(clerk_id=clerk_id, email=clerk_email, full_name=clerk_name)
    db.add(user)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        user = await db.scalar(select(User).where(User.clerk_id == clerk_id))
        if user is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Unable to sync Clerk user",
            ) from None
    await db.refresh(user)
    return user


def display_status_for(
    campaign: Campaign,
    lead_count: int,
    outreach_sent_count: int,
    terminal_lead_count: int,
) -> str:
    if campaign.status == "paused":
        return "paused"
    if campaign.status == "completed" or (lead_count > 0 and terminal_lead_count == lead_count):
        return "completed"
    if campaign.status == "active" or outreach_sent_count > 0:
        return "active"
    if lead_count > 0:
        return "ready"
    return "new_setting_up"


def to_response(
    campaign: Campaign,
    lead_count: int = 0,
    message_count: int = 0,
    outreach_sent_count: int = 0,
    terminal_lead_count: int = 0,
) -> CampaignResponse:
    return CampaignResponse(
        id=campaign.id,
        name=campaign.name,
        description=campaign.description,
        icp_description=campaign.icp_description,
        status=campaign.status,
        display_status=display_status_for(
            campaign,
            lead_count,
            outreach_sent_count,
            terminal_lead_count,
        ),
        lead_count=lead_count,
        message_count=message_count,
        created_at=campaign.created_at,
        updated_at=campaign.updated_at,
    )


def campaign_counts_query(user_id: UUID):
    return (
        select(
            Campaign,
            func.count(distinct(Lead.id)).label("lead_count"),
            func.count(distinct(Message.id)).label("message_count"),
            func.count(distinct(Message.id))
            .filter(Message.status.in_(OUTREACH_SENT_STATUSES))
            .label("outreach_sent_count"),
            func.count(distinct(Lead.id))
            .filter(Lead.status.in_(TERMINAL_LEAD_STATUSES))
            .label("terminal_lead_count"),
        )
        .outerjoin(Lead, Lead.campaign_id == Campaign.id)
        .outerjoin(Message, Message.campaign_id == Campaign.id)
        .where(Campaign.user_id == user_id)
        .group_by(Campaign.id)
    )


async def get_campaign_response(
    db: AsyncSession,
    user_id: UUID,
    campaign_id: UUID,
) -> CampaignResponse:
    result = await db.execute(campaign_counts_query(user_id).where(Campaign.id == campaign_id))
    row = result.one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Campaign not found")
    campaign, lead_count, message_count, outreach_sent_count, terminal_lead_count = row
    return to_response(
        campaign,
        lead_count,
        message_count,
        outreach_sent_count,
        terminal_lead_count,
    )


@router.get("", response_model=list[CampaignResponse])
async def list_campaigns(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[CampaignResponse]:
    result = await db.execute(campaign_counts_query(user.id).order_by(Campaign.created_at.desc()))
    return [
        to_response(
            campaign,
            lead_count,
            message_count,
            outreach_sent_count,
            terminal_lead_count,
        )
        for campaign, lead_count, message_count, outreach_sent_count, terminal_lead_count in result.all()
    ]


@router.post("", response_model=CampaignResponse, status_code=status.HTTP_201_CREATED)
async def create_campaign(
    payload: CampaignCreate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> CampaignResponse:
    campaign = Campaign(
        user_id=user.id,
        name=payload.name,
        description=payload.description,
        icp_description=payload.icp_description,
        status=payload.status,
    )
    db.add(campaign)
    await db.commit()
    await db.refresh(campaign)
    return await get_campaign_response(db, user.id, campaign.id)


@router.get("/{campaign_id}", response_model=CampaignResponse)
async def get_campaign(
    campaign_id: UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> CampaignResponse:
    return await get_campaign_response(db, user.id, campaign_id)


@router.patch("/{campaign_id}", response_model=CampaignResponse)
async def update_campaign(
    campaign_id: UUID,
    payload: CampaignUpdate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> CampaignResponse:
    campaign = await db.scalar(
        select(Campaign).where(Campaign.id == campaign_id, Campaign.user_id == user.id)
    )
    if campaign is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Campaign not found")

    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(campaign, field, value)
    campaign.updated_at = datetime.now(UTC)

    await db.commit()
    return await get_campaign_response(db, user.id, campaign.id)


@router.delete("/{campaign_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_campaign(
    campaign_id: UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Response:
    campaign = await db.scalar(
        select(Campaign).where(Campaign.id == campaign_id, Campaign.user_id == user.id)
    )
    if campaign is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Campaign not found")

    await db.delete(campaign)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
