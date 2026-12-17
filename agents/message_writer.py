"""Message Writer: drafts 3 cold-email variants for a lead's selected contact.

Minimal implementation (restored because the original was never saved to the
repo). Uses the lead, its research profile, persona and campaign context.
"""

import logging
import os
from time import perf_counter
from typing import Any
from uuid import UUID

from sqlalchemy import delete, select

from agents.persona_builder import parse_ai_json, prompt_value
from database.connection import AsyncSessionLocal
from database.models import AgentRun, Campaign, Lead, LeadProfile, Message, User
from integrations import llm_client
from services.claim_check import claim_check, claim_corpus
from services.memory_service import get_history_block, history_prompt_block
from services.notion_playbooks import get_playbook_context, playbook_meta, playbook_prompt_block

logger = logging.getLogger(__name__)

VARIANT_IDS = ("A", "B", "C")


def _clean(value: Any) -> str:
    return str(value).strip() if value is not None else ""


def _build_prompt(
    lead: Lead,
    raw: dict[str, Any],
    persona: dict[str, Any],
    campaign: Campaign | None,
    sender_name: str,
    playbook: dict[str, Any] | None = None,
) -> tuple[str, str]:
    system = (
        "You write short, specific B2B cold emails that get replies. You only use facts given to you. "
        "Never invent metrics, customers or events. No placeholders like [Name] or {company}. "
        "Return ONLY valid JSON. No markdown. No code fences."
    )
    style = persona.get("communication_style") if isinstance(persona.get("communication_style"), dict) else {}
    prompt = f"""Write 3 different cold email variants to this contact.

CONTACT: {lead.contact_name} ({lead.contact_title or 'Unknown title'}) at {raw.get('company_name') or lead.company_name}
COMPANY: industry {raw.get('industry') or lead.industry or 'Unknown'}, size {raw.get('company_size') or lead.company_size or 'Unknown'}
RECENT SIGNALS: {prompt_value(raw.get('recent_signal_summary') or raw.get('recent_news_summaries') or raw.get('hiring_signals'))}
PAIN SIGNALS: {prompt_value(raw.get('pain_signals'))}

PERSONA:
Summary: {prompt_value(persona.get('persona_summary'))}
Tone: {prompt_value(style.get('tone'))}; format: {prompt_value(style.get('preferred_format'))}
Pain points: {prompt_value(persona.get('pain_points'))}
Outreach angle: {prompt_value(persona.get('outreach_angle'))}
Do: {prompt_value(persona.get('email_dos'))}
Avoid: {prompt_value(persona.get('email_donts'))}
Subject line style: {prompt_value(persona.get('best_subject_line_style'))}

WHAT WE OFFER (campaign):
Name: {prompt_value(campaign.name if campaign else None)}
Description: {prompt_value(campaign.description if campaign else None)}
Ideal customer: {prompt_value(campaign.icp_description if campaign else None)}

SENDER NAME for the sign-off: {sender_name or 'leave the sign-off as just "Best,"'}

Rules: 60-120 words each, plain text, greet by first name, one clear low-friction ask,
each variant uses a different angle. Do not add an unsubscribe line or address (added automatically).

Return ONLY this JSON:
{{"variants": [
  {{"angle": "short label", "subject": "subject line", "body": "full email body with line breaks as \\n"}},
  {{"angle": "...", "subject": "...", "body": "..."}},
  {{"angle": "...", "subject": "...", "body": "..."}}
]}}"""
    prompt += "\n\n" + playbook_prompt_block(playbook)
    return system, prompt


async def write_email_variants(lead_id: str, user_id: str) -> list[Message]:
    started_at = perf_counter()
    lead_uuid, user_uuid = UUID(lead_id), UUID(user_id)
    async with AsyncSessionLocal() as db:
        lead = await db.scalar(select(Lead).where(Lead.id == lead_uuid, Lead.user_id == user_uuid))
        if lead is None:
            raise ValueError("Lead not found")
        if not lead.contact_name:
            raise ValueError("No contact found for this lead. Research it first.")
        profile = await db.scalar(select(LeadProfile).where(LeadProfile.lead_id == lead.id))
        raw = profile.raw_enrichment if profile and isinstance(profile.raw_enrichment, dict) else {}
        persona = profile.persona_profile if profile and isinstance(profile.persona_profile, dict) else {}
        campaign = None
        if lead.campaign_id:
            campaign = await db.scalar(
                select(Campaign).where(Campaign.id == lead.campaign_id, Campaign.user_id == user_uuid)
            )
        user = await db.get(User, user_uuid)
        sender_name = _clean(os.getenv("SENDER_NAME")) or _clean(user.full_name if user else "")

        playbook = await get_playbook_context(user_uuid, lead.campaign_id)
        system, prompt = _build_prompt(lead, raw, persona, campaign, sender_name, playbook)
        history, history_items = await get_history_block(user_uuid, lead.id)
        prompt += history_prompt_block(history)
        run_input = {"lead_id": lead_id, "channel": "email"}
        try:
            parsed = parse_ai_json(await llm_client.complete(system, prompt))
            variants = [
                v for v in (parsed.get("variants") or [])
                if isinstance(v, dict) and _clean(v.get("subject")) and _clean(v.get("body"))
            ][:3]
            if not variants:
                raise RuntimeError("The AI returned no usable email variants; try again")
        except Exception as exc:
            db.add(AgentRun(
                user_id=user_uuid, lead_id=lead.id, agent_name="message_writer", status="failed",
                input=run_input, error=str(exc), duration_ms=int((perf_counter() - started_at) * 1000),
            ))
            await db.commit()
            raise

        corpus = claim_corpus(
            playbook["text"] if playbook else None, playbook["digest"] if playbook else None, raw, persona,
            campaign.icp_description if campaign else None, campaign.description if campaign else None,
        )
        claims = [claim_check(f"{_clean(v.get('subject'))}\n{_clean(v.get('body'))}", corpus) for v in variants]

        # Replace unsent drafts for this lead; never touch sent messages.
        await db.execute(
            delete(Message).where(
                Message.lead_id == lead.id,
                Message.user_id == user_uuid,
                Message.channel == "email",
                Message.status.in_(("draft", "approved")),
                Message.step == 0,
            )
        )
        messages = [
            Message(
                lead_id=lead.id,
                campaign_id=lead.campaign_id,
                user_id=user_uuid,
                channel="email",
                direction="outbound",
                subject=_clean(v.get("subject"))[:500],
                body=_clean(v.get("body")).replace("\\n", "\n"),
                status="draft",
                variant=VARIANT_IDS[index],
                meta={"quality_passed": not claims[index], "quality_issues": claims[index], "history_items": history_items, **playbook_meta(playbook)},
            )
            for index, v in enumerate(variants)
        ]
        db.add_all(messages)
        db.add(AgentRun(
            user_id=user_uuid, lead_id=lead.id, agent_name="message_writer", status="completed",
            input=run_input,
            output={"variants": len(messages), "angles": [_clean(v.get("angle")) for v in variants]},
            duration_ms=int((perf_counter() - started_at) * 1000),
        ))
        await db.commit()
        logger.info("[Message Writer] %s variants written for lead %s", len(messages), lead_id)
        return messages
