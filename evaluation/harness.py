"""Temporary rows for evaluation runs, and their cleanup.

Every fixture is fictional (domains end in .example, the contact address is
contact@eval.example) and lives under a campaign named "[EVAL] {run_id8}".
Callers remove fixtures in a finally block; cleanup_orphans() removes anything
an interrupted run left behind once it is an hour old.

The writer creates no Redis keys (only the researcher and persona builder
cache in Redis, and evaluation never calls them), so there are none to delete.
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import delete, func, select

from database.connection import AsyncSessionLocal
from database.models import AgentRun, Campaign, CampaignPlaybook, Lead, LeadProfile, Message, Playbook

logger = logging.getLogger(__name__)

EVAL_PREFIX = "[EVAL] "
PLAYBOOK_SOURCE_PREFIX = "eval:"
CONTACT_EMAIL = "contact@eval.example"
ORPHAN_AGE = timedelta(hours=1)
LEAD_FIELDS = (
    "company_name", "company_domain", "company_size", "industry", "country",
    "contact_name", "contact_title", "signal_type", "signal_strength",
)


def campaign_name(run_id: Any) -> str:
    return f"{EVAL_PREFIX}{str(run_id)[:8]}"


def _domain(value: Any) -> str:
    """Force a fictional domain: anything not ending in .example gets it appended."""
    text = str(value or "company").strip().lower()
    return text if text.endswith(".example") else f"{text.split('/')[0]}.example"


async def create_campaign(user_id: UUID, run_id: Any, campaign: dict[str, Any] | None = None) -> UUID:
    campaign = campaign or {}
    async with AsyncSessionLocal() as db:
        row = Campaign(
            user_id=user_id,
            name=campaign_name(run_id),
            description=campaign.get("description") or campaign.get("name"),
            icp_description=campaign.get("icp"),
            status="draft",
        )
        db.add(row)
        await db.commit()
        return row.id


async def create_lead(user_id: UUID, campaign_id: UUID, lead: dict[str, Any] | None = None) -> UUID:
    lead = lead or {}
    values = {key: lead.get(key) for key in LEAD_FIELDS}
    values["company_name"] = values["company_name"] or "Eval Company"
    values["company_domain"] = _domain(values["company_domain"] or values["company_name"].replace(" ", ""))
    async with AsyncSessionLocal() as db:
        row = Lead(user_id=user_id, campaign_id=campaign_id, contact_email=CONTACT_EMAIL, status="ready", **values)
        db.add(row)
        await db.commit()
        return row.id


async def build_writer_fixture(user_id: UUID, run_id: Any, case_input: dict[str, Any]) -> dict[str, Any]:
    """Create campaign, lead, lead profile and (when the case has one) a linked playbook.

    Returns the ids to pass to cleanup(). Rows created before a failure are
    still returned through the exception's `ids` attribute.
    """
    ids: dict[str, Any] = {"user_id": user_id, "campaign_ids": [], "lead_ids": [], "playbook_ids": []}
    try:
        campaign_id = await create_campaign(user_id, run_id, case_input.get("campaign"))
        ids["campaign_ids"].append(campaign_id)
        lead_id = await create_lead(user_id, campaign_id, case_input.get("lead"))
        ids["lead_ids"].append(lead_id)
        enrichment = dict(case_input.get("enrichment") or {})
        enrichment.setdefault("company_name", (case_input.get("lead") or {}).get("company_name"))
        async with AsyncSessionLocal() as db:
            db.add(LeadProfile(
                lead_id=lead_id,
                raw_enrichment=enrichment,
                persona_profile=case_input.get("persona") or {},
                tech_stack=case_input.get("tech_stack") or enrichment.get("tech_stack") or [],
                pain_signals=case_input.get("pain_signals") or enrichment.get("pain_signals") or [],
                cached_at=datetime.now(UTC),
            ))
            playbook = case_input.get("playbook")
            if playbook:
                book = Playbook(
                    user_id=user_id,
                    source=f"{PLAYBOOK_SOURCE_PREFIX}{uuid.uuid4()}",
                    title=playbook.get("title") or "Eval playbook",
                    content_text=playbook.get("text") or "",
                    digest=playbook.get("digest"),
                    last_synced_at=datetime.now(UTC),  # fresh, so the writer never tries a Notion refresh
                )
                db.add(book)
                await db.flush()
                ids["playbook_ids"].append(book.id)
                db.add(CampaignPlaybook(campaign_id=campaign_id, playbook_id=book.id))
            await db.commit()
        ids["lead_id"], ids["campaign_id"] = lead_id, campaign_id
        return ids
    except Exception as exc:
        exc.ids = ids  # type: ignore[attr-defined]
        raise


async def cleanup(ids: dict[str, Any] | None) -> dict[str, int]:
    """Delete fixture rows: the leads' agent runs and messages first, then leads, playbooks and campaigns."""
    if not ids:
        return {"leads": 0, "campaigns": 0}
    lead_ids = list(ids.get("lead_ids") or [])
    campaign_ids = list(ids.get("campaign_ids") or [])
    playbook_ids = list(ids.get("playbook_ids") or [])
    removed = {"leads": 0, "campaigns": 0}
    async with AsyncSessionLocal() as db:
        if lead_ids:
            # agent_runs.lead_id is ON DELETE SET NULL, so these would otherwise stay and reach Analytics.
            await db.execute(delete(AgentRun).where(AgentRun.lead_id.in_(lead_ids)))
            await db.execute(delete(Message).where(Message.lead_id.in_(lead_ids)))
            removed["leads"] = (await db.execute(delete(Lead).where(Lead.id.in_(lead_ids)))).rowcount or 0
        if playbook_ids:
            await db.execute(delete(Playbook).where(Playbook.id.in_(playbook_ids)))
        if campaign_ids:
            await db.execute(delete(Message).where(Message.campaign_id.in_(campaign_ids)))
            removed["campaigns"] = (
                await db.execute(delete(Campaign).where(Campaign.id.in_(campaign_ids), Campaign.name.like(f"{EVAL_PREFIX}%")))
            ).rowcount or 0
        await db.commit()
    return removed


async def cleanup_orphans(max_age: timedelta = ORPHAN_AGE) -> dict[str, int]:
    """Remove "[EVAL]" campaigns (with their leads and rows) and eval playbooks older than max_age, for all users."""
    cutoff = datetime.now(UTC) - max_age
    async with AsyncSessionLocal() as db:
        campaign_ids = list(await db.scalars(
            select(Campaign.id).where(Campaign.name.like(f"{EVAL_PREFIX}%"), Campaign.created_at < cutoff)
        ))
        lead_ids = list(await db.scalars(select(Lead.id).where(Lead.campaign_id.in_(campaign_ids)))) if campaign_ids else []
        # A lead whose campaign was already removed keeps the fictional contact address.
        lead_ids += list(await db.scalars(
            select(Lead.id).where(Lead.contact_email == CONTACT_EMAIL, Lead.campaign_id.is_(None), Lead.created_at < cutoff)
        ))
        playbook_ids = list(await db.scalars(
            select(Playbook.id).where(Playbook.source.like(f"{PLAYBOOK_SOURCE_PREFIX}%"), Playbook.created_at < cutoff)
        ))
    removed = await cleanup({"lead_ids": lead_ids, "campaign_ids": campaign_ids, "playbook_ids": playbook_ids})
    if removed["leads"] or removed["campaigns"] or playbook_ids:
        logger.info("[Eval] cleanup removed leads=%s campaigns=%s", removed["leads"], removed["campaigns"])
    return removed


async def count_eval_rows() -> dict[str, int]:
    """Leftover fixture rows of any age (used by tests and the overview)."""
    async with AsyncSessionLocal() as db:
        campaigns = await db.scalar(select(func.count(Campaign.id)).where(Campaign.name.like(f"{EVAL_PREFIX}%")))
        leads = await db.scalar(select(func.count(Lead.id)).where(Lead.contact_email == CONTACT_EMAIL))
        playbooks = await db.scalar(select(func.count(Playbook.id)).where(Playbook.source.like(f"{PLAYBOOK_SOURCE_PREFIX}%")))
    return {"campaigns": int(campaigns or 0), "leads": int(leads or 0), "playbooks": int(playbooks or 0)}
