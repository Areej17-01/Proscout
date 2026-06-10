from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from database.connection import get_db
from database.models import Campaign

router = APIRouter(prefix="/campaigns", tags=["campaigns"])


class CampaignCreate(BaseModel):
    name: str
    icp: str | None = None
    settings: dict[str, Any] = Field(default_factory=dict)


@router.get("")
async def list_campaigns(db: AsyncSession = Depends(get_db)) -> dict[str, list[dict[str, Any]]]:
    rows = (await db.execute(select(Campaign).order_by(Campaign.created_at.desc()))).scalars().all()
    return {
        "campaigns": [
            {
                "id": str(campaign.id),
                "user_id": str(campaign.user_id),
                "name": campaign.name,
                "description": campaign.description,
                "status": campaign.status,
                "icp_description": campaign.icp_description,
                "created_at": campaign.created_at.isoformat() if campaign.created_at else None,
                "updated_at": campaign.updated_at.isoformat() if campaign.updated_at else None,
            }
            for campaign in rows
        ]
    }


@router.post("", status_code=status.HTTP_202_ACCEPTED)
async def create_campaign(payload: CampaignCreate) -> dict[str, Any]:
    raise HTTPException(
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        detail="Campaign creation requires the authenticated user persistence path to be connected.",
    )
