"""Facts and numbered sources for the Lost Deal Analyzer (Feature 19). No AI here.

build_facts() reads only what Proscout recorded about one lead and returns
- facts:   categories and numbers, never names or email addresses. They are stored and counted in patterns.
- sources: S1..Sn, the only things the analyzer may cite. Conversation text is not stored with a
  report: each source keeps a ref, and hydrate_sources() reads the text back, so it disappears
  together with the lead or the note.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import func, select

from database.connection import AsyncSessionLocal
from database.models import (
    AgentRun,
    CampaignPlaybook,
    EmailSuppression,
    Lead,
    LeadProfile,
    MemoryItem,
    Message,
    OutreachSequence,
    Signal,
)
from services.memory_service import LEAD_NOTES_SOURCE, SENT_STATUSES

MAX_EMAILS = 4
MAX_REPLIES = 5
MAX_NOTES = 5
EMAIL_CHARS = 400
REPLY_CHARS = 800
NOTE_CHARS = 800
CATEGORY_CHARS = 80
RELEVANCE = ("ideal", "acceptable", "fallback")
LEAD_NOTES_REF = "lead_notes"
UNVERIFIED_CLAIM = "Unverified claim"  # how services/claim_check.py starts its issues
ANALYSIS_MARK = "\n[Proscout's reading of it: "
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")

REPLY_STAGES = {
    "not_interested": "replied_not_interested",
    "objection": "replied_objection",
    "not_now": "replied_not_now",
}

# First match wins.
TITLE_BUCKETS = (
    ("ic", r"\b(assistant|intern)\b"),
    ("vp", r"\b(vp|svp|evp|avp|vice[ -]president)\b"),
    ("ceo_founder", r"\b(ceo|chief executive|(co-?)?founder|president|managing director|(?<!product )(?<!process )owner)\b"),
    ("c_level", r"\b(c[tfomrdip]o|ciso|chief(?! of staff))\b"),
    ("director_head", r"\b(director|head)\b"),
    ("manager", r"\b(manager|supervisor|team lead|chief of staff)\b"),
)


def title_bucket(title: str | None) -> str:
    text = (title or "").lower()
    if not text.strip():
        return "unknown"
    return next((bucket for bucket, pattern in TITLE_BUCKETS if re.search(pattern, text)), "ic")


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _category(value: Any) -> str | None:
    text = " ".join(str(value or "").split())
    return text[:CATEGORY_CHARS] or None


def _number(value: Any) -> int | None:
    try:
        return int(round(float(value)))
    except (TypeError, ValueError):
        return None


def _clip(text: str | None, limit: int) -> str:
    text = (text or "").strip()
    return text if len(text) <= limit else f"{text[:limit].rstrip()}..."


def _day(when: datetime) -> str:
    return f"{when:%b} {when.day}, {when.year}"


# ------------------------------------------------------------------- source text


def _email_text(message: Message) -> str:
    return f"Subject: {message.subject or ''}\n{_clip(message.body, EMAIL_CHARS)}"


def _reply_text(text: str, meta: dict[str, Any]) -> str:
    details = [
        f"{label}: {meta[key]}"
        for key, label in (("intent", "intent"), ("objection_type", "objection"), ("summary", "summary"))
        if meta.get(key)
    ]
    return _clip(text, REPLY_CHARS) + (f"{ANALYSIS_MARK}{'; '.join(details)}]" if details else "")


def _reply_meta(message: Message) -> dict[str, Any]:
    return _dict(_dict(message.meta).get("reply_analysis"))


async def hydrate_sources(
    user_id: UUID, lead_id: UUID | None, sources: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Fill in the text of email, reply and note sources from the records they point to."""
    refs = {s["ref"] for s in sources if s.get("text") is None}
    ids = [UUID(ref) for ref in refs if ref != LEAD_NOTES_REF]
    texts: dict[str, str] = {}
    if refs and lead_id:
        async with AsyncSessionLocal() as db:
            for message in await db.scalars(select(Message).where(Message.user_id == user_id, Message.id.in_(ids))):
                inbound = message.direction == "inbound"
                texts[str(message.id)] = (
                    _reply_text(message.body, _reply_meta(message)) if inbound else _email_text(message)
                )
            for item in await db.scalars(
                select(MemoryItem).where(MemoryItem.user_id == user_id, MemoryItem.id.in_(ids))
            ):
                texts[str(item.id)] = (
                    _reply_text(item.text, _dict(item.meta)) if item.kind == "reply" else _clip(item.text, NOTE_CHARS)
                )
            if LEAD_NOTES_REF in refs:
                notes = await db.scalar(select(Lead.notes).where(Lead.id == lead_id, Lead.user_id == user_id))
                if notes:
                    texts[LEAD_NOTES_REF] = _clip(notes, NOTE_CHARS)
    return [
        s if s.get("text") is not None else {**s, "text": texts.get(s["ref"], "This source was deleted.")}
        for s in sources
    ]


# ------------------------------------------------------------------------- facts


def _contact_scores(raw: dict[str, Any], email: str) -> tuple[str, int | None]:
    """(relevance, fit score) of the selected contact, matched by email in the research data."""
    found = raw.get("contacts_found")
    contacts = [c for c in found if isinstance(c, dict)] if isinstance(found, list) else []
    contacts.append(_dict(raw.get("primary_contact")))
    for contact in contacts:
        if email and str(contact.get("email") or "").strip().lower() == email:
            relevance = str(contact.get("relevance") or "").strip().lower()
            fit = _number(contact.get("fit_score"))
            if relevance in RELEVANCE or fit is not None:
                return (relevance if relevance in RELEVANCE else "unknown"), fit
    return "unknown", None


def _approach(angles: Any, variant: str | None, names: list[str | None]) -> str | None:
    """The writer's label for the variant that was sent, without names or addresses."""
    index = "ABC".find(variant or "-")
    if index < 0 or not isinstance(angles, list) or index >= len(angles):
        return None
    label = EMAIL_RE.sub("[email]", str(angles[index] or ""))
    for name in names:
        if name and len(name.strip()) > 2:
            label = re.sub(rf"\b{re.escape(name.strip())}\b", "them", label, flags=re.IGNORECASE)
    return (_category(label) or "").lower() or None


def stall_stage(facts: dict[str, Any]) -> str:
    """First match wins."""
    if facts["unsubscribed"]:
        return "unsubscribed"
    if facts["bounced"]:
        return "bounced"
    if facts["replied"]:
        return REPLY_STAGES.get(facts["reply_intent"], "replied_other")
    if facts["clicks"]:
        return "clicked_no_reply"
    if facts["opens"]:
        return "opened_no_reply"
    if not facts["tracking_data"]:
        return "no_tracking_data"
    return "delivered_no_open" if facts["delivered"] else "sent_no_data"


def _event_line(number: int, message: Message) -> str:
    parts = []
    if message.delivered_at:
        parts.append(f"delivered {_day(message.delivered_at)}")
    if message.open_count:
        parts.append(f"opened {message.open_count} time(s)")
    if message.click_count:
        parts.append(f"link clicked {message.click_count} time(s)")
    if message.status == "bounced":
        parts.append(f"bounced ({message.bounce_type or 'unknown type'})")
    if message.status == "complained":
        parts.append("marked as spam")
    if message.status == "failed":
        parts.append("rejected by the email provider")
    return f"Email {number}: {', '.join(parts) or 'no delivery or open event recorded'}"


def _fact_lines(facts: dict[str, Any]) -> list[tuple[str, str]]:
    """One readable line per key fact. Each becomes a source the analyzer can cite."""
    if facts["replied"]:
        reply = f"The contact replied (intent: {facts['reply_intent'] or 'not classified'})"
    elif facts["reply_intent"]:
        reply = "Only an automatic out-of-office reply was recorded; no person replied"
    else:
        reply = "No reply was recorded"
    fit, persona = facts["contact_fit_score"], facts["persona_overall_fit"]
    lines = [
        (
            "activity",
            f"{facts['emails_sent']} email(s) sent, {facts['followups_sent']} of them follow-ups, "
            f"over {facts['days_active']} day(s)",
        ),
        ("replied", reply),
        ("contact_title_bucket", f"Contact level: {facts['contact_title_bucket']}"),
        (
            "contact_relevance",
            f"Contact authority from research: {facts['contact_relevance']}, "
            f"fit score {'not recorded' if fit is None else f'{fit} of 100'}",
        ),
        ("persona_overall_fit", f"Persona fit: {'not recorded' if persona is None else f'{persona} of 10'}"),
        (
            "signal_type",
            f"Buying signal: {facts['signal_type']} ({facts['signal_strength'] or 'strength not recorded'})"
            if facts["signal_type"]
            else "No buying signal was recorded for this lead",
        ),
        (
            "has_playbook",
            "A messaging playbook is attached to the campaign"
            if facts["has_playbook"]
            else "No messaging playbook is attached",
        ),
    ]
    if facts["initial_approach"]:
        lines.append(("initial_approach", f"Approach of the first email: {facts['initial_approach']}"))
    if not facts["tracking_data"]:
        lines.append(("tracking_data", "No delivery or open tracking exists, so it is unknown whether emails were seen"))
    if facts["send_mode"] != "live":
        lines.append(("send_mode", "Emails ran in test mode to our own inbox, so opens and clicks are not the contact's"))
    if facts["claim_issues"]:
        lines.append(("claim_issues", "A sent email contained a statistic that could not be verified"))
    if facts["unsubscribed"]:
        lines.append(("unsubscribed", "The contact unsubscribed"))
    return lines


async def build_facts(user_id: UUID, lead_id: UUID) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """(facts, sources) for one lead. Raises LookupError when the lead is not this user's."""
    async with AsyncSessionLocal() as db:
        lead = await db.scalar(select(Lead).where(Lead.id == lead_id, Lead.user_id == user_id))
        if lead is None:
            raise LookupError("Lead not found")
        profile = await db.scalar(select(LeadProfile).where(LeadProfile.lead_id == lead_id))
        messages = (
            await db.scalars(
                select(Message)
                .where(Message.lead_id == lead_id, Message.user_id == user_id, Message.channel == "email")
                .order_by(func.coalesce(Message.sent_at, Message.replied_at, Message.created_at))
            )
        ).all()
        memory = (
            await db.scalars(
                select(MemoryItem)
                .where(
                    MemoryItem.lead_id == lead_id,
                    MemoryItem.user_id == user_id,
                    MemoryItem.kind.in_(("note", "reply", "outcome")),
                )
                .order_by(MemoryItem.occurred_at)
            )
        ).all()
        sequence = await db.scalar(
            select(OutreachSequence)
            .where(OutreachSequence.lead_id == lead_id)
            .order_by(OutreachSequence.created_at.desc())
            .limit(1)
        )
        signal = await db.scalar(
            select(Signal)
            .where(Signal.lead_id == lead_id, Signal.user_id == user_id)
            .order_by(Signal.detected_at.desc())
            .limit(1)
        )
        email = (lead.contact_email or "").strip().lower()
        suppression = None
        if email:
            suppression = await db.scalar(
                select(EmailSuppression.reason).where(
                    EmailSuppression.user_id == user_id, EmailSuppression.email == email
                )
            )
        playbook_id = None
        if lead.campaign_id:
            playbook_id = await db.scalar(
                select(CampaignPlaybook.playbook_id).where(CampaignPlaybook.campaign_id == lead.campaign_id)
            )
        sent = [
            m
            for m in messages
            if m.direction == "outbound"
            and (m.status in SENT_STATUSES or (m.status == "failed" and m.sent_at is not None))
        ]
        initial = next((m for m in sent if int(m.step or 0) == 0), None)
        angles = None
        if initial is not None:
            # The writer saves its drafts and its run in one transaction, so their created_at is identical.
            angles = await db.scalar(
                select(AgentRun.output["angles"])
                .where(
                    AgentRun.lead_id == lead_id,
                    AgentRun.agent_name == "message_writer",
                    AgentRun.created_at == initial.created_at,
                )
                .limit(1)
            )

    # (id, when, text, analysis). A logged reply is a message; its memory item is only a copy.
    replies = [
        (str(m.id), m.replied_at or m.created_at, m.body, _reply_meta(m)) for m in messages if m.direction == "inbound"
    ]
    known = {reply[0] for reply in replies}
    replies += [
        (str(item.id), item.occurred_at, item.text, _dict(item.meta))
        for item in memory
        if item.kind == "reply" and str(item.source_message_id) not in known
    ]
    replies.sort(key=lambda reply: reply[1])
    human = [reply for reply in replies if reply[3].get("intent") != "out_of_office"]
    last_reply = (human or replies or [None])[-1]
    analysis = last_reply[3] if last_reply else {}

    raw = _dict(profile.raw_enrichment if profile else None)
    persona_score = _dict(_dict(profile.persona_profile if profile else None).get("persona_score"))
    relevance, contact_fit = _contact_scores(raw, email)
    sent_times = [m.sent_at for m in sent if m.sent_at]
    ends = [*sent_times, *(m.last_event_at for m in sent if m.last_event_at), *(reply[1] for reply in replies)]
    ends += [item.occurred_at for item in memory if item.kind == "outcome"]
    if sequence is not None and sequence.status in ("stopped", "completed"):
        ends.append(sequence.updated_at)
    before_reply = [when for when in sent_times if human and when <= human[0][1]]
    modes = {"live" if m.send_mode == "live" else "test" for m in sent}

    facts: dict[str, Any] = {
        "industry": _category(raw.get("industry") or lead.industry),
        "company_size": _category(raw.get("company_size") or lead.company_size),
        "funding_stage": _category(raw.get("funding_stage")),
        "growth_stage": _category(raw.get("growth_stage")),
        "signal_type": lead.signal_type or (signal.signal_type if signal else None),
        "signal_strength": lead.signal_strength or (signal.signal_strength if signal else None),
        "contact_title_bucket": title_bucket(lead.contact_title),
        "contact_relevance": relevance,
        "contact_fit_score": contact_fit,
        "persona_overall_fit": _number(persona_score.get("overall_fit")),
        "campaign_id": str(lead.campaign_id) if lead.campaign_id else None,
        "has_playbook": playbook_id is not None,
        "initial_variant": initial.variant if initial else None,
        "initial_approach": _approach(
            angles,
            initial.variant if initial else None,
            [lead.company_name, raw.get("company_name"), lead.contact_name, *(lead.contact_name or "").split()],
        ),
        "channel": "email" if sent else None,
        "send_mode": "mixed" if len(modes) > 1 else next(iter(modes), None),
        "emails_sent": len(sent),
        "followups_sent": sum(1 for m in sent if int(m.step or 0) >= 1),
        "days_active": max(0, (max(ends) - min(sent_times)).days) if sent_times else 0,
        "delivered": sum(1 for m in sent if m.delivered_at),
        "opens": sum(int(m.open_count or 0) for m in sent),
        "clicks": sum(int(m.click_count or 0) for m in sent),
        "bounced": any(m.status == "bounced" for m in sent),
        "complained": any(m.status == "complained" for m in sent),
        "send_failed": any(m.status == "failed" for m in sent),
        "replied": bool(human),
        "reply_intent": analysis.get("intent"),
        "reply_objection_type": analysis.get("objection_type"),
        "time_to_reply_hours": (
            round((human[0][1] - max(before_reply)).total_seconds() / 3600, 1) if before_reply else None
        ),
        "tracking_data": any(m.last_event_type for m in sent),
        "unsubscribed": suppression == "unsubscribed" or any(r[3].get("intent") == "unsubscribe" for r in human),
        "claim_issues": any(
            str(issue).startswith(UNVERIFIED_CLAIM)
            for m in sent
            for issue in (_dict(m.meta).get("quality_issues") or [])
        ),
    }
    facts["stall_stage"] = stall_stage(facts)

    sources: list[dict[str, Any]] = []

    def add(kind: str, ref: str, text: str | None = None, at: datetime | None = None, **extra: Any) -> None:
        when = at.isoformat() if at else None
        sources.append({"id": f"S{len(sources) + 1}", "type": kind, "ref": ref, "text": text, "at": when, **extra})

    shown = sent if len(sent) <= MAX_EMAILS else [sent[0], *sent[-(MAX_EMAILS - 1):]]
    for message in shown:
        add("email", str(message.id), at=message.sent_at, step=int(message.step or 0))
    for ref, when, _body, meta in replies[-MAX_REPLIES:]:
        # intent and objection feed the analyzer's rule check
        add("reply", ref, at=when, intent=meta.get("intent"), objection_type=meta.get("objection_type"))
    notes = [item for item in memory if item.kind == "note"]
    for item in notes[-MAX_NOTES:]:
        add("note", str(item.id), at=item.occurred_at)
    copied = any(_dict(item.meta).get("source") == LEAD_NOTES_SOURCE for item in notes)
    if (lead.notes or "").strip() and not copied and len(notes) < MAX_NOTES:
        add("note", LEAD_NOTES_REF)
    if facts["tracking_data"]:
        for message in shown:
            add("event", str(message.id), _event_line(sent.index(message) + 1, message))
    for key, line in _fact_lines(facts):
        add("fact", key, line)
    return facts, sources
