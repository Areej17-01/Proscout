import json
import logging
import os
import re
from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, Header, HTTPException, Response, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy import distinct, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from database.connection import get_db
from database.models import Campaign, Lead, Message, User
from schemas.campaigns import (
    AnalyzeSamplesRequest,
    AnalyzeSamplesResponse,
    CampaignCreate,
    CampaignResponse,
    CampaignUpdate,
    GenerateIcpRequest,
    GenerateIcpResponse,
    SuggestedIcpOption,
    SuggestIcpRequest,
    SuggestIcpResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/campaigns", tags=["campaigns"])

OUTREACH_SENT_STATUSES = {"sent", "delivered", "opened", "clicked", "replied"}
TERMINAL_LEAD_STATUSES = {"meeting_booked", "lost"}

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
AI_UNAVAILABLE_DETAIL = "AI service unavailable, please try again"


def _openrouter_api_key() -> str | None:
    return os.getenv("OPENROUTER_API_KEY") or os.getenv("OPEN_ROUTER_API_KEY")


def _openrouter_model() -> str:
    return (
        os.getenv("OPENROUTER_MODEL")
        or os.getenv("OPEN_ROUTER_MODEL")
        or "openai/gpt-4o"
    )


async def call_openrouter(prompt: str, system: str) -> str:
    """Call OpenRouter's chat completions endpoint and return the message content.

    Raises HTTPException(500) if the call fails for any reason.
    """
    api_key = _openrouter_api_key()
    if not api_key:
        logger.error("OpenRouter API key is not configured")
        raise HTTPException(status_code=500, detail=AI_UNAVAILABLE_DETAIL)

    payload = {
        "model": _openrouter_model(),
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": prompt},
        ],
        "max_tokens": 1000,
        "temperature": 0.7,
    }
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    try:
        async with httpx.AsyncClient(timeout=60.0) as client:
            response = await client.post(OPENROUTER_URL, json=payload, headers=headers)
            response.raise_for_status()
            data = response.json()
        return data["choices"][0]["message"]["content"]
    except Exception:  # noqa: BLE001 - any failure is surfaced as 500 to the client
        logger.exception("OpenRouter call failed")
        raise HTTPException(status_code=500, detail=AI_UNAVAILABLE_DETAIL) from None


def parse_ai_json(content: str) -> dict:
    """Parse a JSON object from a model response, tolerating markdown fences."""
    text = (content or "").strip()
    if text.startswith("```"):
        # Strip ```json ... ``` or ``` ... ``` fences.
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        # Fall back to the first {...} block found in the response.
        match = re.search(r"\{.*\}", text, re.DOTALL)
        if match:
            try:
                return json.loads(match.group(0))
            except json.JSONDecodeError:
                pass
    logger.error("Failed to parse AI JSON response: %s", text[:500])
    raise HTTPException(status_code=500, detail=AI_UNAVAILABLE_DETAIL)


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


# --- ICP wizard: AI-assisted ICP generation ---


@router.post("/analyze-samples", response_model=AnalyzeSamplesResponse)
async def analyze_samples(
    payload: AnalyzeSamplesRequest,
    user: User = Depends(get_current_user),
) -> AnalyzeSamplesResponse:
    domains = [domain.strip() for domain in payload.domains if domain.strip()]
    if not (2 <= len(domains) <= 20):
        raise HTTPException(status_code=400, detail="Provide between 2 and 20 domains")
    if any(len(domain) > 100 for domain in domains):
        raise HTTPException(status_code=400, detail="Each domain must be 100 characters or fewer")

    system = (
        "You are an expert B2B sales strategist. Analyze the provided company domains and "
        "identify their common characteristics to generate a precise Ideal Customer Profile "
        "(ICP). Respond with ONLY a JSON object, no markdown, no explanation."
    )
    prompt = f"""Analyze these company domains and find what they have in common: {', '.join(domains)}

Based on what you know about these companies, identify:
- Industry/vertical
- Company size range
- Geographic focus
- Likely buyer persona (job title)
- Common pain points
- Growth stage

Return ONLY this JSON:
{{
  "icp_title": "short descriptive title for this ICP",
  "icp_description": "2-3 paragraph ICP description ready to use as a campaign target definition. Be specific about company characteristics, decision maker profile, and pain points.",
  "key_patterns": ["pattern1", "pattern2", "pattern3"],
  "suggested_campaign_name": "suggested name for this campaign"
}}"""

    content = await call_openrouter(prompt, system)
    data = parse_ai_json(content)
    patterns = data.get("key_patterns") or []
    if not isinstance(patterns, list):
        patterns = [str(patterns)]
    return AnalyzeSamplesResponse(
        icp_title=str(data.get("icp_title", "")).strip(),
        icp_description=str(data.get("icp_description", "")).strip(),
        key_patterns=[str(item).strip() for item in patterns if str(item).strip()],
        suggested_campaign_name=str(data.get("suggested_campaign_name", "")).strip(),
    )


@router.post("/generate-icp", response_model=GenerateIcpResponse)
async def generate_icp(
    payload: GenerateIcpRequest,
    user: User = Depends(get_current_user),
) -> GenerateIcpResponse:
    system = (
        "You are an expert B2B sales strategist who writes precise, actionable Ideal Customer "
        "Profiles used by outbound sales agents. Respond with ONLY a JSON object, no markdown, "
        "no explanation."
    )
    prompt = f"""Generate a detailed ICP based on these parameters:
Industry: {payload.industry}
Company size: {payload.company_size}
Region: {payload.region}
Target job title: {payload.job_title}
Problem we solve: {payload.problem_description}

Return ONLY this JSON:
{{
  "icp_title": "short descriptive title",
  "icp_description": "2-3 paragraph ICP ready to use as an outbound campaign target definition. Include: company characteristics, decision maker profile, likely pain points, buying triggers, and what good fit looks like vs bad fit."
}}"""

    content = await call_openrouter(prompt, system)
    data = parse_ai_json(content)
    return GenerateIcpResponse(
        icp_title=str(data.get("icp_title", "")).strip(),
        icp_description=str(data.get("icp_description", "")).strip(),
    )


@router.post("/suggest-icp", response_model=SuggestIcpResponse)
async def suggest_icp(
    payload: SuggestIcpRequest,
    user: User = Depends(get_current_user),
) -> SuggestIcpResponse:
    product = payload.product_description.strip()
    if not (30 <= len(product) <= 2000):
        raise HTTPException(
            status_code=400,
            detail="Product description must be between 30 and 2000 characters",
        )

    system = (
        "You are an expert B2B sales strategist and go-to-market advisor. Given a product "
        "description, suggest 3 distinct Ideal Customer Profiles ordered from most to least "
        "likely to convert. Respond with ONLY a JSON object, no markdown, no explanation."
    )
    prompt = f"""Based on this product description, suggest 3 different Ideal Customer Profiles:

Product: {product}

For each ICP consider different customer segments that would genuinely benefit. Make them meaningfully different from each other — different industries, sizes, or use cases.

Return ONLY this JSON:
{{
  "options": [
    {{
      "title": "short ICP title",
      "icp_description": "detailed 2-3 paragraph ICP",
      "best_for": "one sentence on why this segment is a strong fit",
      "estimated_market_size": "small/medium/large"
    }},
    {{...}},
    {{...}}
  ]
}}"""

    content = await call_openrouter(prompt, system)
    data = parse_ai_json(content)
    raw_options = data.get("options")
    if not isinstance(raw_options, list) or not raw_options:
        logger.error("suggest-icp response missing options array")
        raise HTTPException(status_code=500, detail=AI_UNAVAILABLE_DETAIL)

    options = [
        SuggestedIcpOption(
            title=str(option.get("title", "")).strip(),
            icp_description=str(option.get("icp_description", "")).strip(),
            best_for=str(option.get("best_for", "")).strip(),
            estimated_market_size=str(option.get("estimated_market_size", "")).strip(),
        )
        for option in raw_options
        if isinstance(option, dict)
    ]
    return SuggestIcpResponse(options=options)
