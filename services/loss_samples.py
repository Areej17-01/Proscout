"""Development only: 14 invented loss reports so the Insights page has something to show. No AI call."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import delete

from database.connection import AsyncSessionLocal
from database.models import LossReport
from services.loss_facts import stall_stage

# (reason, confidence, loss type, relevance, title level, signal, approach, emails, opens, clicks,
#  reply intent, objection, industry, days ago, what the report says)
SAMPLES = (
    ("no_engagement", "medium", "no_response", "ideal", "vp", "funding", "cost reduction", 4, 0, 0, None, None, "Software", 4, "Four emails were delivered and none was opened or answered."),
    ("no_engagement", "medium", "no_response", "acceptable", "director_head", "hiring", "time savings", 4, 3, 0, None, None, "Software", 9, "The emails were opened three times but nobody replied."),
    ("no_engagement", "medium", "no_response", "ideal", "ceo_founder", "funding", "growth after funding", 4, 5, 1, None, None, "Fintech", 12, "The contact opened five times and clicked once, then went quiet."),
    ("no_engagement", "low", "no_response", "fallback", "ic", None, "time savings", 3, 0, 0, None, None, "Healthcare", 18, "Three emails were delivered without an open or a reply."),
    ("no_engagement", "low", "no_response", "unknown", "manager", "hiring", "cost reduction", 4, 1, 0, None, None, "Retail", 26, "One open was recorded across four emails and there was no reply."),
    ("wrong_contact", "high", "not_interested", "fallback", "ic", "hiring", "time savings", 2, 2, 0, "objection", "authority", "Software", 7, "The contact replied that a different team owns this decision."),
    ("wrong_contact", "medium", "no_response", "fallback", "manager", None, "cost reduction", 4, 2, 0, None, None, "Logistics", 33, "Research marked this contact as low authority and no reply came."),
    ("timing", "high", "other", "ideal", "vp", "funding", "growth after funding", 2, 4, 1, "not_now", "timing", "Fintech", 15, "The contact asked to be contacted again next quarter."),
    ("timing", "high", "other", "acceptable", "director_head", "expansion", "growth after funding", 3, 3, 0, "not_now", "timing", "Software", 41, "The reply said the team is busy with a migration until spring."),
    ("competitor", "high", "not_interested", "ideal", "ceo_founder", "hiring", "cost reduction", 1, 2, 0, "not_interested", "competitor", "Software", 21, "The contact replied that they already use another tool."),
    ("competitor", "high", "not_interested", "ideal", "c_level", "funding", "time savings", 2, 3, 1, "objection", "competitor", "Healthcare", 52, "The reply named an existing vendor with a running contract."),
    ("budget", "high", "other", "acceptable", "vp", None, "cost reduction", 2, 2, 0, "objection", "price", "Retail", 37, "The contact replied that there is no budget this year."),
    ("deliverability", "high", "no_response", "unknown", "unknown", None, "time savings", 1, 0, 0, None, None, "Logistics", 29, "The first email bounced, so the contact never received it."),
    ("unsubscribed", "high", "unsubscribed", "fallback", "manager", "hiring", "growth after funding", 2, 1, 0, None, None, "Software", 63, "The contact unsubscribed after the second email."),
)
ACTIONS = {
    "no_engagement": "Try a different contact at this company before writing again",
    "wrong_contact": "Find the person who owns this decision",
    "timing": "Set a reminder for the date the contact gave",
    "competitor": "Ask what they would change about their current tool",
    "budget": "Come back before their next budget cycle",
    "deliverability": "Verify the address before sending again",
    "unsubscribed": "Do not contact this person again",
}


def _row(user_id: UUID, number: int, sample: tuple, now: datetime) -> LossReport:
    (reason, confidence, loss_type, relevance, level, signal, approach, emails, opens, clicks,
     intent, objection, industry, days_ago, text) = sample
    bounced = reason == "deliverability"
    facts: dict[str, Any] = {
        "industry": industry, "company_size": "51-200", "funding_stage": None, "growth_stage": None,
        "signal_type": signal, "signal_strength": "medium" if signal else None,
        "contact_title_bucket": level, "contact_relevance": relevance,
        "contact_fit_score": {"ideal": 95, "acceptable": 60, "fallback": 20}.get(relevance),
        "persona_overall_fit": 7, "campaign_id": None, "has_playbook": False,
        "initial_variant": "A", "initial_approach": approach, "channel": "email", "send_mode": "live",
        "emails_sent": emails, "followups_sent": emails - 1, "days_active": (0, 3, 7, 10)[emails - 1],
        "delivered": 0 if bounced else emails, "opens": opens, "clicks": clicks,
        "bounced": bounced, "complained": False, "send_failed": False,
        "replied": intent is not None, "reply_intent": intent, "reply_objection_type": objection,
        "time_to_reply_hours": 20.0 if intent else None, "tracking_data": True,
        "unsubscribed": loss_type == "unsubscribed", "claim_issues": False,
    }
    facts["stall_stage"] = stall_stage(facts)
    sources = [
        {"id": "S1", "type": "fact", "ref": "activity", "text": f"{emails} email(s) sent, {emails - 1} of them follow-ups", "at": None},
        {"id": "S2", "type": "reply" if intent else "event", "ref": "sample", "text": f"Sample text. {text}", "at": None},
    ]
    worked = [{"text": f"The emails were opened {opens} time(s).", "source_ids": ["S2"]}] if opens else []
    return LossReport(
        user_id=user_id, lead_id=None, sample=True, status="completed", loss_type=loss_type,
        stall_stage=facts["stall_stage"], primary_reason=reason, confidence=confidence, summary=text, facts=facts,
        analyzed_at=now - timedelta(days=days_ago),
        report={
            "sample_company": f"Sample company {number}",
            "primary_reason": reason, "contributing_factors": [], "confidence": confidence,
            "evidence": [{"claim": text, "source_ids": ["S2"]}],
            "what_worked": worked, "what_didnt": [],
            "hypotheses": ["The subject line may not have stood out."] if reason == "no_engagement" else [],
            "recommended_actions": [{"text": ACTIONS[reason], "source_ids": ["S2"]}],
            "reengage": {
                "worth_it": reason in ("timing", "budget"),
                "suggested_wait_days": 90 if reason in ("timing", "budget") else None,
                "angle": None,
            },
            "summary": text, "validation_notes": [], "sources": sources,
        },
    )


async def remove_samples(user_id: UUID) -> int:
    async with AsyncSessionLocal() as db:
        result = await db.execute(delete(LossReport).where(LossReport.user_id == user_id, LossReport.sample.is_(True)))
        await db.commit()
    return result.rowcount


async def add_samples(user_id: UUID) -> int:
    """Replace any earlier samples, so clicking twice does not double them."""
    now = datetime.now(UTC)
    async with AsyncSessionLocal() as db:
        await db.execute(delete(LossReport).where(LossReport.user_id == user_id, LossReport.sample.is_(True)))
        db.add_all([_row(user_id, number, sample, now) for number, sample in enumerate(SAMPLES, start=1)])
        await db.commit()
    return len(SAMPLES)
