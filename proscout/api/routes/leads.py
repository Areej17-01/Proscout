from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from database.connection import get_db
from database.models import Lead

router = APIRouter(prefix="/leads", tags=["leads"])


class LeadCreate(BaseModel):
    company: str
    domain: str | None = None
    contact: dict[str, Any] | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


@router.get("")
async def list_leads(db: AsyncSession = Depends(get_db)) -> dict[str, list[dict[str, Any]]]:
    rows = (await db.execute(select(Lead).order_by(Lead.created_at.desc()))).scalars().all()
    return {
        "leads": [
            {
                "id": str(lead.id),
                "user_id": str(lead.user_id),
                "campaign_id": str(lead.campaign_id) if lead.campaign_id else None,
                "company_name": lead.company_name,
                "company_domain": lead.company_domain,
                "company_size": lead.company_size,
                "industry": lead.industry,
                "country": lead.country,
                "contact_name": lead.contact_name,
                "contact_title": lead.contact_title,
                "contact_email": lead.contact_email,
                "contact_linkedin": lead.contact_linkedin,
                "status": lead.status,
                "signal_type": lead.signal_type,
                "signal_strength": lead.signal_strength,
                "notes": lead.notes,
                "created_at": lead.created_at.isoformat() if lead.created_at else None,
                "updated_at": lead.updated_at.isoformat() if lead.updated_at else None,
            }
            for lead in rows
        ]
    }


@router.post("", status_code=status.HTTP_202_ACCEPTED)
async def create_lead(payload: LeadCreate) -> dict[str, Any]:
    raise HTTPException(
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        detail="Lead creation requires the authenticated user persistence path to be connected.",
    )
