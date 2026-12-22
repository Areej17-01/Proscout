"""Analytics queries (Feature 20). Read-only. No AI calls.

Rows are loaded once per request (without email bodies) and counted in Python, so one
definition is used everywhere. Day buckets for the daily series are computed in Postgres
with AT TIME ZONE ANALYTICS_TZ.

Definitions (also returned in each response under "definitions"):
- Sent email: an outbound message with sent_at and a sent status (failed sends are not counted).
- Mode: live = send_mode "live"; test = "test" or not set; demo = "demo" (counts as live only
  when include_demo is on). mode=auto is "live" when any live send is in range, else "all".
- Contacted (in range): a lead whose FIRST sent email (in the mode) falls in the range.
- Replied lead: a lead with an inbound reply message, or status replied / meeting_booked.
- Reply rate: replied leads / contacted leads (lead level, same cohort).
- Tracked email: a sent email with at least one delivery webhook event.
"""

from __future__ import annotations

import os
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import bindparam, func, or_, select, text, true
from sqlalchemy.ext.asyncio import AsyncSession

from database.models import (
    AgentMessage,
    AgentRun,
    Campaign,
    Lead,
    LeadProfile,
    LossReport,
    Message,
    PipelineRun,
    Signal,
    SignalScan,
)
from services.analytics.stats import (
    GROUP_LOW_N,
    change,
    compare_rates,
    mean,
    percentile,
    rate_block,
)
from services.loss_facts import _approach, _contact_scores
from services.memory_service import SENT_STATUSES

DEMO_PREFIX = "[DEMO]"
MODES = ("auto", "all", "live", "test")
DAYS = (7, 30, 90)
UNVERIFIED_CLAIM = "Unverified claim"
SCORING_NOTE = "Small groups are noisy. This shows association, not cause."
NO_WINNER = "not enough data to call a winner"
RUNNING_FRESH = timedelta(minutes=15)  # a "running" row older than this is treated as stuck, not running

# Agents shown as cards on the Agents page, in page order.
CARD_AGENTS = (
    "signal_watcher", "lead_researcher", "persona_builder", "message_writer",
    "outreach_executor", "followup_scheduler", "crm_logger", "lost_deal_analyzer",
)
# Agents whose runs call the AI model (a cache hit makes no call).
AI_AGENTS = ("lead_researcher", "persona_builder", "message_writer", "followup_writer", "lost_deal_analyzer", "signal_watcher")
# Typical credits one uncached research would have used (Apollo 1, Prospeo up to 3, Tavily 2).
RESEARCH_TYPICAL = {"apollo": 1, "prospeo": 3, "tavily": 2}
PERSONA_TYPICAL = {"tavily": 2}

CREDIT_SOURCES = {
    "apollo": ("estimated", "Proscout counts 1 credit per company enrichment call; the number is not read from Apollo."),
    "prospeo": ("exact", "Read from Prospeo responses (free results count as 0). Includes pipeline contact searches."),
    "tavily": (
        "exact",
        "From Tavily's reported usage (1 per search when Tavily does not report it). Research, signal scans and "
        "persona searches; persona searches are only known for each contact's latest persona build.",
    ),
    "ai_calls": ("estimated", "One call counted per AI agent run that was not a cache hit; retries are not counted."),
    "ai_tokens": (
        "estimated",
        "Agents record an approximate token count (research and persona log a fixed 1000 per run); "
        "the provider's real usage is not stored.",
    ),
}
LIMIT_ENV = {"apollo": "APOLLO_MONTHLY_CREDITS", "prospeo": "PROSPEO_MONTHLY_CREDITS", "tavily": "TAVILY_MONTHLY_CREDITS"}


# ------------------------------------------------------------------ scope


def tz_name() -> str:
    name = (os.getenv("ANALYTICS_TZ") or "UTC").strip() or "UTC"
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return "UTC"
    return name


@dataclass
class Scope:
    user_id: UUID
    days: int = 30
    campaign_id: UUID | None = None
    mode: str = "auto"
    include_demo: bool = False
    tz: str = field(default_factory=tz_name)
    now: datetime = field(default_factory=lambda: datetime.now(UTC))

    def __post_init__(self) -> None:
        zone = ZoneInfo(self.tz)
        today = self.now.astimezone(zone).date()
        self.start = datetime.combine(today - timedelta(days=self.days - 1), time.min, zone).astimezone(UTC)
        self.end = self.now
        self.prev_start = self.start - (self.end - self.start)
        self.month_start = datetime.combine(today.replace(day=1), time.min, zone).astimezone(UTC)
        self.first_day = today - timedelta(days=self.days - 1)
        self.last_day = today

    def cache_key(self, endpoint: str, *extra: Any) -> tuple:
        return (str(self.user_id), endpoint, self.days, str(self.campaign_id), self.mode, self.include_demo, self.tz, *extra)


def in_range(when: datetime | None, start: datetime, end: datetime) -> bool:
    return when is not None and start <= when < end


def send_mode_of(message: Any) -> str:
    if message.send_mode == "demo":
        return "demo"
    return "live" if message.send_mode == "live" else "test"


def modes_for(mode_resolved: str, include_demo: bool) -> set[str]:
    demo = {"demo"} if include_demo else set()
    if mode_resolved == "live":
        return {"live"} | demo
    if mode_resolved == "test":
        return {"test"}
    return {"live", "test"} | demo


def is_email(message: Any) -> bool:
    """Analytics counts emails only; WhatsApp conversations (Feature 22) are not outreach sends."""
    return (message.channel or "email") == "email"


def is_sent(message: Any) -> bool:
    return (
        is_email(message) and message.direction == "outbound" and message.sent_at is not None
        and message.status in SENT_STATUSES
    )


def is_tracked(message: Any) -> bool:
    return bool(message.last_event_type or message.delivered_at or message.bounced_at or message.complained_at)


def is_delivered(message: Any) -> bool:
    return bool(message.delivered_at or message.opened_at or message.clicked_at)


def is_opened(message: Any) -> bool:
    return bool(message.opened_at or (message.open_count or 0) > 0)


def _demo_flag(value: Any) -> bool:
    return value is True or str(value).lower() == "true"


def _names(lead: Any) -> str:
    contact = (lead.contact_name or "").strip() if lead else ""
    company = (lead.company_name or "").strip() if lead else ""
    if contact and company:
        return f"{contact} at {company}"
    return contact or company or "a lead"


# ------------------------------------------------------------------ data


class Data:
    """The user's campaigns, leads and messages after the demo and campaign filters."""

    def __init__(self, scope: Scope) -> None:
        self.scope = scope
        self.campaigns: dict[UUID, Any] = {}
        self.demo_campaigns: set[UUID] = set()
        self.leads: dict[UUID, Any] = {}
        self.filtered_ids: set[UUID] = set()  # leads that exist but are hidden (demo or another campaign)
        self.profiles: dict[UUID, Any] = {}
        self.messages: list[Any] = []
        self.sent: list[Any] = []
        self.inbound: dict[UUID, list[datetime]] = defaultdict(list)
        self.replied_leads: set[UUID] = set()
        self.counts = {"live_sent": 0, "test_sent": 0, "demo_sent": 0}
        self.has_demo = False
        self.mode_resolved = "all"
        self.modes: set[str] = set()

    def lead_ok(self, lead_id: UUID | None) -> bool:
        return lead_id in self.leads

    def campaign_ok(self, campaign_id: Any) -> bool:
        """For rows that only know a campaign id (signals, scans, pipeline runs)."""
        cid = _uuid(campaign_id)
        if cid is not None and cid in self.demo_campaigns and not self.scope.include_demo:
            return False
        return self.scope.campaign_id is None or cid == self.scope.campaign_id

    def mode_sent(self) -> list[Any]:
        return [m for m in self.sent if send_mode_of(m) in self.modes]

    def first_sends(self) -> dict[UUID, datetime]:
        first: dict[UUID, datetime] = {}
        for message in self.mode_sent():
            if message.lead_id not in first or message.sent_at < first[message.lead_id]:
                first[message.lead_id] = message.sent_at
        return first


def _uuid(value: Any) -> UUID | None:
    if value is None or isinstance(value, UUID):
        return value
    try:
        return UUID(str(value))
    except ValueError:
        return None


async def load(db: AsyncSession, scope: Scope, *, scoring: bool = False) -> Data:
    data = Data(scope)
    uid = scope.user_id
    for row in (await db.execute(select(Campaign.id, Campaign.name, Campaign.status).where(Campaign.user_id == uid))).all():
        if (row.name or "").startswith(DEMO_PREFIX):
            data.demo_campaigns.add(row.id)
        if row.id in data.demo_campaigns and not scope.include_demo:
            continue
        data.campaigns[row.id] = row
    data.has_demo = bool(data.demo_campaigns)

    lead_rows = (
        await db.execute(
            select(
                Lead.id, Lead.campaign_id, Lead.company_name, Lead.contact_name, Lead.contact_email, Lead.status,
                Lead.signal_type, Lead.signal_strength, Lead.created_at,
            ).where(Lead.user_id == uid)
        )
    ).all()
    all_leads = {row.id: row for row in lead_rows}
    for row in lead_rows:
        demo = row.campaign_id in data.demo_campaigns
        if (demo and not scope.include_demo) or (scope.campaign_id is not None and row.campaign_id != scope.campaign_id):
            data.filtered_ids.add(row.id)
            continue
        data.leads[row.id] = row

    profile_cols = [
        LeadProfile.lead_id,
        LeadProfile.raw_enrichment.is_not(None).label("researched"),
        LeadProfile.persona_profile.is_not(None).label("persona"),
    ]
    if scoring:
        profile_cols += [
            LeadProfile.raw_enrichment["contacts_found"].label("contacts_found"),
            LeadProfile.raw_enrichment["primary_contact"].label("primary_contact"),
            LeadProfile.persona_profile["persona_score"].label("persona_score"),
        ]
    if data.leads:
        rows = (
            await db.execute(select(*profile_cols).join(Lead, Lead.id == LeadProfile.lead_id).where(Lead.user_id == uid))
        ).all()
        data.profiles = {row.lead_id: row for row in rows if row.lead_id in data.leads}

    message_rows = (
        await db.execute(
            select(
                Message.id, Message.lead_id, Message.direction, Message.status, Message.step, Message.variant,
                Message.channel, Message.send_mode, Message.sent_at, Message.created_at, Message.replied_at,
                Message.delivered_at, Message.opened_at, Message.clicked_at, Message.bounced_at,
                Message.complained_at, Message.open_count, Message.last_event_type, Message.meta,
            ).where(Message.user_id == uid)
        )
    ).all()
    for message in message_rows:
        lead = all_leads.get(message.lead_id)
        demo = message.send_mode == "demo" or (lead is not None and lead.campaign_id in data.demo_campaigns)
        if demo:
            data.has_demo = True
        if scope.campaign_id is not None and (lead is None or lead.campaign_id != scope.campaign_id):
            continue
        if is_sent(message) and in_range(message.sent_at, scope.start, scope.end):
            data.counts[f"{send_mode_of(message)}_sent"] += 1
        if demo and not scope.include_demo:
            continue
        if message.lead_id not in data.leads:
            continue
        data.messages.append(message)
        if is_sent(message):
            data.sent.append(message)
        elif message.direction == "inbound":
            data.inbound[message.lead_id].append(message.replied_at or message.created_at)

    for lead_id, lead in data.leads.items():
        if data.inbound.get(lead_id) or lead.status in ("replied", "meeting_booked"):
            data.replied_leads.add(lead_id)
    for times in data.inbound.values():
        times.sort()

    live_in_range = data.counts["live_sent"] + (data.counts["demo_sent"] if scope.include_demo else 0)
    if scope.mode == "auto":
        data.mode_resolved = "live" if live_in_range else "all"
    else:
        data.mode_resolved = scope.mode
    data.modes = modes_for(data.mode_resolved, scope.include_demo)
    return data


def envelope(data: Data, **body: Any) -> dict[str, Any]:
    scope = data.scope
    return {
        "range": {"from": scope.start.isoformat(), "to": scope.end.isoformat(), "tz": scope.tz, "days": scope.days},
        "mode": scope.mode,
        "mode_resolved": data.mode_resolved,
        "include_demo": scope.include_demo,
        "campaign_id": str(scope.campaign_id) if scope.campaign_id else None,
        "counts": data.counts,
        "has_demo": data.has_demo,
        "generated_at": datetime.now(UTC).isoformat(),
        "cached": False,
        **body,
    }


DEFINITIONS = {
    "contacted": "Leads whose first sent email (in this mode) falls in the range.",
    "replied": "Contacted leads with a logged reply, or marked Replied or Meeting booked.",
    "reply_rate": "Replied leads / contacted leads.",
    "meetings": "Contacted leads marked Meeting booked.",
    "tracking_coverage": "Sent emails with at least one delivery webhook event / sent emails.",
    "opens": "Opens are a rough signal (image loading, privacy proxies), not reads.",
}


# ------------------------------------------------------------------ overview


def period(data: Data, start: datetime, end: datetime, lead_ids: set[UUID] | None = None) -> dict[str, Any]:
    keep = (lambda lid: lid in lead_ids) if lead_ids is not None else (lambda lid: True)
    first = data.first_sends()
    sent = [m for m in data.mode_sent() if in_range(m.sent_at, start, end) and keep(m.lead_id)]
    contacted = {lid for lid, when in first.items() if in_range(when, start, end) and keep(lid)}
    replied = contacted & data.replied_leads
    meetings = {lid for lid in contacted if data.leads[lid].status == "meeting_booked"}
    tracked = [m for m in sent if is_tracked(m)]
    return {
        "leads_added": sum(1 for lid, lead in data.leads.items() if in_range(lead.created_at, start, end) and keep(lid)),
        "contacted": len(contacted),
        "contacted_ids": contacted,
        "emails_sent": len(sent),
        "replies": len(replied),
        "reply_rate": rate_block(len(replied), len(contacted)),
        "meetings": len(meetings),
        "tracking_coverage": rate_block(len(tracked), len(sent)),
        "delivery_rate": rate_block(sum(1 for m in tracked if is_delivered(m)), len(tracked)) if tracked else None,
        "open_rate": rate_block(sum(1 for m in tracked if is_opened(m)), len(tracked)) if tracked else None,
    }


def _kpi(current: Any, previous: Any, *, rate: bool = False) -> dict[str, Any]:
    if rate:
        cur = current["rate"] if current else None
        prev = previous["rate"] if previous else None
        return {"value": current, "change": change(cur, prev)}
    return {"value": current, "change": change(current, previous)}


async def _pipeline_rows(db: AsyncSession, data: Data, since: datetime) -> list[Any]:
    rows = (
        await db.execute(
            select(
                PipelineRun.id, PipelineRun.lead_id, PipelineRun.campaign_id, PipelineRun.trigger, PipelineRun.status,
                PipelineRun.steps, PipelineRun.created_at, PipelineRun.started_at, PipelineRun.finished_at,
            ).where(PipelineRun.user_id == data.scope.user_id, PipelineRun.created_at >= since)
        )
    ).all()
    out = []
    for row in rows:
        if row.trigger == "demo" and not data.scope.include_demo:
            continue
        if not data.campaign_ok(row.campaign_id) or (data.scope.campaign_id and row.lead_id not in data.leads):
            continue
        out.append(row)
    return out


async def _signal_rows(db: AsyncSession, data: Data, since: datetime) -> list[Any]:
    rows = (
        await db.execute(
            select(
                Signal.id, Signal.lead_id, Signal.campaign_id, Signal.company_name, Signal.signal_type,
                Signal.signal_strength, Signal.status, Signal.detected_at, Signal.raw_data["demo"].label("demo"),
            ).where(Signal.user_id == data.scope.user_id, Signal.detected_at >= since)
        )
    ).all()
    out = []
    for row in rows:
        if _demo_flag(row.demo):
            data.has_demo = True
            if not data.scope.include_demo:
                continue
        if data.campaign_ok(row.campaign_id):
            out.append(row)
    return out


def funnel(data: Data) -> dict[str, Any]:
    scope = data.scope
    cohort = {lid for lid, lead in data.leads.items() if in_range(lead.created_at, scope.start, scope.end)}
    by_lead: dict[UUID, list[Any]] = defaultdict(list)
    for message in data.messages:
        by_lead[message.lead_id].append(message)
    mode_sent = defaultdict(list)
    for message in data.mode_sent():
        mode_sent[message.lead_id].append(message)

    def profile(lid: UUID, attr: str) -> bool:
        row = data.profiles.get(lid)
        return bool(row and getattr(row, attr))

    researched = {lid for lid in cohort if profile(lid, "researched")}
    contact = {lid for lid in cohort if (data.leads[lid].contact_email or "").strip()}
    persona = {lid for lid in cohort if profile(lid, "persona")}
    drafted = {
        lid for lid in cohort
        if any(is_email(m) and m.direction == "outbound" and int(m.step or 0) == 0 for m in by_lead.get(lid, []))
    }
    contacted = {lid for lid in cohort if mode_sent.get(lid)}
    tracked_leads = {lid for lid in contacted if any(is_tracked(m) for m in mode_sent[lid])}
    delivered = {lid for lid in tracked_leads if any(is_delivered(m) for m in mode_sent[lid])}
    opened = {lid for lid in tracked_leads if any(is_opened(m) for m in mode_sent[lid])}
    replied = contacted & data.replied_leads
    meetings = {lid for lid in replied if data.leads[lid].status == "meeting_booked"}
    has_tracking = bool(tracked_leads)

    added = len(cohort)
    stages = [
        ("added", "Added", cohort, None),
        ("researched", "Researched", researched, cohort),
        ("contact_found", "Contact found", contact, researched),
        ("persona_built", "Persona built", persona, contact),
        ("drafted", "Drafted", drafted, persona),
        ("contacted", "Contacted", contacted, drafted),
        ("delivered", "Delivered", delivered if has_tracking else None, tracked_leads),
        ("opened", "Opened", opened if has_tracking else None, delivered),
        ("replied", "Replied", replied, contacted),
        ("meeting_booked", "Meeting booked", meetings, replied),
    ]
    out = []
    for key, label, members, parent in stages:
        if members is None:
            out.append({"key": key, "label": label, "count": None, "tracked_only": True,
                        "note": "Not tracked: no delivery webhook events for these emails."})
            continue
        item = {
            "key": key,
            "label": label,
            "count": len(members),
            "from_previous": rate_block(len(members & parent), len(parent)) if parent is not None else None,
            "from_added": rate_block(len(members), added) if key != "added" else None,
        }
        if key in ("delivered", "opened"):
            item["tracked_only"] = True
            item["note"] = f"Out of {len(tracked_leads)} contacted leads with tracked emails."
        out.append(item)
    return {"stages": out, "has_tracking": has_tracking}


async def daily_series(db: AsyncSession, data: Data) -> dict[str, Any]:
    scope = data.scope
    params: dict[str, Any] = {"u": scope.user_id, "a": scope.start, "b": scope.end, "tz": scope.tz,
                              "modes": sorted(data.modes)}
    lead_filter = ""
    if scope.campaign_id:
        lead_filter += " AND l.campaign_id = :cid"
        params["cid"] = scope.campaign_id
    if data.demo_campaigns and not scope.include_demo:
        lead_filter += " AND (l.campaign_id IS NULL OR l.campaign_id NOT IN :demo_ids)"
        params["demo_ids"] = list(data.demo_campaigns)
    mode_sql = "CASE WHEN m.send_mode = 'live' THEN 'live' WHEN m.send_mode = 'demo' THEN 'demo' ELSE 'test' END IN :modes"
    sent_sql = f"COALESCE(m.channel, 'email') = 'email' AND m.direction = 'outbound' AND m.sent_at IS NOT NULL AND m.status IN :sent_statuses AND {mode_sql}"
    params["sent_statuses"] = list(SENT_STATUSES)
    signal_filter = "" if scope.include_demo else " AND COALESCE(s.raw_data->>'demo', 'false') <> 'true'"
    if scope.campaign_id:
        signal_filter += " AND s.campaign_id = :cid"
    sql = f"""
        SELECT 'leads' AS s, (l.created_at AT TIME ZONE :tz)::date AS d, count(*) AS n FROM leads l
         WHERE l.user_id = :u AND l.created_at >= :a AND l.created_at < :b {lead_filter} GROUP BY 2
        UNION ALL
        SELECT 'sent', (m.sent_at AT TIME ZONE :tz)::date, count(*) FROM messages m JOIN leads l ON l.id = m.lead_id
         WHERE m.user_id = :u AND {sent_sql} AND m.sent_at >= :a AND m.sent_at < :b {lead_filter} GROUP BY 2
        UNION ALL
        SELECT 'opened', (m.opened_at AT TIME ZONE :tz)::date, count(*) FROM messages m JOIN leads l ON l.id = m.lead_id
         WHERE m.user_id = :u AND {sent_sql} AND m.opened_at >= :a AND m.opened_at < :b {lead_filter} GROUP BY 2
        UNION ALL
        SELECT 'replied', (COALESCE(m.replied_at, m.created_at) AT TIME ZONE :tz)::date, count(*)
          FROM messages m JOIN leads l ON l.id = m.lead_id
         WHERE m.user_id = :u AND m.direction = 'inbound' AND COALESCE(m.replied_at, m.created_at) >= :a
           AND COALESCE(m.replied_at, m.created_at) < :b {lead_filter} GROUP BY 2
        UNION ALL
        SELECT 'signals', (s.detected_at AT TIME ZONE :tz)::date, count(*) FROM signals s
         WHERE s.user_id = :u AND s.detected_at >= :a AND s.detected_at < :b {signal_filter} GROUP BY 2
    """
    statement = text(sql).bindparams(bindparam("modes", expanding=True), bindparam("sent_statuses", expanding=True))
    if "demo_ids" in params:
        statement = statement.bindparams(bindparam("demo_ids", expanding=True))
    rows = (await db.execute(statement, params)).all()
    counts: dict[str, dict[date, int]] = defaultdict(dict)
    for series, day, n in rows:
        counts[series][day] = int(n)
    days = [scope.first_day + timedelta(days=i) for i in range((scope.last_day - scope.first_day).days + 1)]
    names = {"leads": "Leads added", "sent": "Emails sent", "opened": "Opened", "replied": "Replies", "signals": "Signals found"}
    return {
        "days": [d.isoformat() for d in days],
        "series": [{"key": key, "label": label, "values": [counts[key].get(d, 0) for d in days]} for key, label in names.items()],
        "note": "Opened counts only emails with open tracking; opens are a rough signal.",
    }


async def overview(db: AsyncSession, scope: Scope) -> dict[str, Any]:
    data = await load(db, scope)
    cur = period(data, scope.start, scope.end)
    prev = period(data, scope.prev_start, scope.start)
    pipes = await _pipeline_rows(db, data, scope.prev_start)
    signals = await _signal_rows(db, data, scope.prev_start)

    def done(start: datetime, end: datetime) -> int:
        return sum(1 for p in pipes if p.status == "completed" and in_range(p.created_at, start, end))

    def approved(start: datetime, end: datetime) -> int:
        return sum(1 for s in signals if s.status == "approved" and in_range(s.detected_at, start, end))

    kpis = {
        "leads_added": _kpi(cur["leads_added"], prev["leads_added"]),
        "contacted": _kpi(cur["contacted"], prev["contacted"]),
        "emails_sent": _kpi(cur["emails_sent"], prev["emails_sent"]),
        "replies": _kpi(cur["replies"], prev["replies"]),
        "reply_rate": _kpi(cur["reply_rate"], prev["reply_rate"], rate=True),
        "meetings": _kpi(cur["meetings"], prev["meetings"]),
        "tracking_coverage": _kpi(cur["tracking_coverage"], prev["tracking_coverage"], rate=True),
        "delivery_rate": _kpi(cur["delivery_rate"], prev["delivery_rate"], rate=True),
        "open_rate": _kpi(cur["open_rate"], prev["open_rate"], rate=True),
        "pipeline_runs_completed": _kpi(done(scope.start, scope.end), done(scope.prev_start, scope.start)),
        "signals_approved": _kpi(approved(scope.start, scope.end), approved(scope.prev_start, scope.start)),
    }
    all_sent = [m for m in data.mode_sent()]
    dashboard = {
        "total_leads": len(data.leads),
        "active_campaigns": sum(1 for c in data.campaigns.values() if c.status == "active"),
        "emails_sent": len(all_sent),
        "meetings_booked": sum(1 for lead in data.leads.values() if lead.status == "meeting_booked"),
        "note": "All time, in the resolved mode.",
    }
    return envelope(
        data,
        kpis=kpis,
        funnel=funnel(data),
        daily=await daily_series(db, data),
        dashboard=dashboard,
        previous_range={"from": scope.prev_start.isoformat(), "to": scope.start.isoformat()},
        definitions=DEFINITIONS,
    )


# ------------------------------------------------------------------ runs and credits


async def _runs(db: AsyncSession, data: Data, since: datetime) -> list[Any]:
    out_keys = (
        "cache_hit", "apollo_credits_used", "prospeo_credits_used", "tavily_credits_used", "credits_used", "angles",
    )
    rows = (
        await db.execute(
            select(
                AgentRun.id, AgentRun.lead_id, AgentRun.agent_name, AgentRun.status, AgentRun.duration_ms,
                AgentRun.tokens_used, AgentRun.created_at, AgentRun.input["demo"].label("demo"),
                AgentRun.input["campaign_id"].label("input_campaign"),
                *[AgentRun.output[key].label(key) for key in out_keys],
            ).where(AgentRun.user_id == data.scope.user_id, AgentRun.created_at >= since)
        )
    ).all()
    out = []
    for row in rows:
        if _demo_flag(row.demo):
            data.has_demo = True
            if not data.scope.include_demo:
                continue
        if row.lead_id is not None:
            # A hidden lead's runs are skipped; a deleted lead's runs still count when no campaign is selected.
            if row.lead_id not in data.leads and (data.scope.campaign_id is not None or row.lead_id in data.filtered_ids):
                continue
        elif not data.campaign_ok(row.input_campaign) or (data.scope.campaign_id and _uuid(row.input_campaign) != data.scope.campaign_id):
            continue
        out.append(row)
    return out


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


async def _persona_tavily(db: AsyncSession, data: Data, since: datetime) -> list[tuple[datetime, int, UUID]]:
    rows = (
        await db.execute(
            select(
                LeadProfile.lead_id,
                LeadProfile.persona_profile["built_at"].label("built_at"),
                LeadProfile.persona_profile["tavily_credits_used"].label("credits"),
            )
            .join(Lead, Lead.id == LeadProfile.lead_id)
            .where(Lead.user_id == data.scope.user_id, LeadProfile.persona_profile.is_not(None))
        )
    ).all()
    out = []
    for row in rows:
        if row.lead_id not in data.leads or not row.credits:
            continue
        try:
            built = datetime.fromisoformat(str(row.built_at))
        except ValueError:
            continue
        if built.tzinfo is None:
            built = built.replace(tzinfo=UTC)
        if built >= since:
            out.append((built, _int(row.credits), row.lead_id))
    return out


async def _pipeline_prospeo(db: AsyncSession, data: Data, since: datetime) -> list[tuple[datetime, int]]:
    rows = (
        await db.execute(
            select(AgentMessage.created_at, AgentMessage.parts, PipelineRun.lead_id, PipelineRun.trigger)
            .join(PipelineRun, PipelineRun.id == AgentMessage.run_id)
            .where(
                AgentMessage.user_id == data.scope.user_id,
                AgentMessage.from_agent == "contact_finder",
                AgentMessage.kind == "result",
                AgentMessage.created_at >= since,
            )
        )
    ).all()
    out = []
    for row in rows:
        if row.lead_id not in data.leads or (row.trigger == "demo" and not data.scope.include_demo):
            continue
        for part in row.parts if isinstance(row.parts, list) else []:
            payload = part.get("data") if isinstance(part, dict) else None
            if isinstance(payload, dict) and payload.get("prospeo_credits"):
                out.append((row.created_at, _int(payload["prospeo_credits"])))
    return out


async def _scans(db: AsyncSession, data: Data, since: datetime) -> list[Any]:
    rows = (
        await db.execute(
            select(SignalScan.campaign_id, SignalScan.status, SignalScan.started_at, SignalScan.credits_used)
            .where(SignalScan.user_id == data.scope.user_id, SignalScan.started_at >= since)
        )
    ).all()
    return [row for row in rows if data.campaign_ok(row.campaign_id)]


def credit_totals(runs: list[Any], persona: list, prospeo_pipeline: list, scans: list, start: datetime, end: datetime) -> dict[str, int]:
    totals = Counter()
    for run in runs:
        if not in_range(run.created_at, start, end):
            continue
        if run.agent_name == "lead_researcher":
            totals["apollo"] += _int(run.apollo_credits_used)
            totals["prospeo"] += _int(run.prospeo_credits_used)
            totals["tavily"] += _int(run.tavily_credits_used)
        if run.agent_name in AI_AGENTS and run.status in ("completed", "failed") and run.cache_hit is not True:
            totals["ai_calls"] += 1
        totals["ai_tokens"] += _int(run.tokens_used)
    totals["prospeo"] += sum(n for when, n in prospeo_pipeline if in_range(when, start, end))
    totals["tavily"] += sum(n for when, n, _lid in persona if in_range(when, start, end))
    totals["tavily"] += sum(_int(s.credits_used) for s in scans if in_range(s.started_at, start, end))
    return {key: totals.get(key, 0) for key in ("apollo", "prospeo", "tavily", "ai_calls", "ai_tokens")}


def _limit(provider: str) -> int | None:
    raw = (os.getenv(LIMIT_ENV[provider]) or "").strip()
    try:
        value = int(raw)
    except ValueError:
        return None
    return value if value > 0 else None


def _cost_per_million() -> float | None:
    raw = (os.getenv("LLM_COST_PER_1M_TOKENS_USD") or "").strip()
    try:
        value = float(raw)
    except ValueError:
        return None
    return value if value > 0 else None


def _stop_step(steps: Any) -> str | None:
    for entry in steps if isinstance(steps, list) else []:
        if isinstance(entry, dict) and entry.get("status") in ("failed", "input-required", "running"):
            return entry.get("label") or entry.get("step")
    for entry in steps if isinstance(steps, list) else []:
        if isinstance(entry, dict) and entry.get("status") in ("not_run", "pending"):
            return entry.get("label") or entry.get("step")
    return None


async def agents(db: AsyncSession, scope: Scope) -> dict[str, Any]:
    data = await load(db, scope)
    since = min(scope.start, scope.month_start, scope.now - timedelta(days=7))
    runs = await _runs(db, data, since)
    persona = await _persona_tavily(db, data, since)
    prospeo_pipeline = await _pipeline_prospeo(db, data, since)
    scans = await _scans(db, data, since)
    pipes = await _pipeline_rows(db, data, scope.start)
    last_runs = dict(
        (await db.execute(
            select(AgentRun.agent_name, func.max(AgentRun.created_at)).where(AgentRun.user_id == scope.user_id).group_by(AgentRun.agent_name)
        )).all()
    )

    in_scope = [r for r in runs if in_range(r.created_at, scope.start, scope.end)]
    week_ago = scope.now - timedelta(days=7)
    by_agent: dict[str, list[Any]] = defaultdict(list)
    for run in in_scope:
        by_agent[run.agent_name].append(run)
    agent_rows = []
    for name in sorted(set(by_agent) | {r.agent_name for r in runs if r.created_at >= week_ago}):
        items = by_agent.get(name, [])
        done = [r for r in items if r.status == "completed"]
        failed = [r for r in items if r.status == "failed"]
        durations = [r.duration_ms for r in done if r.duration_ms is not None]
        cache_known = [r for r in items if r.cache_hit is not None]
        agent_rows.append({
            "agent": name,
            "runs": len(items),
            "success_rate": rate_block(len(done), len(done) + len(failed), low_n=GROUP_LOW_N),
            "avg_ms": round(mean(durations)) if durations else None,
            "p95_ms": round(percentile(durations, 95)) if durations else None,
            "failures_7d": sum(1 for r in runs if r.agent_name == name and r.status == "failed" and r.created_at >= week_ago),
            "last_run": last_runs.get(name).isoformat() if last_runs.get(name) else None,
            "tokens": {"value": sum(_int(r.tokens_used) for r in items), "label": "estimated", "source": CREDIT_SOURCES["ai_tokens"][1]},
            "cache_hit_rate": rate_block(sum(1 for r in cache_known if r.cache_hit is True), len(cache_known), low_n=GROUP_LOW_N)
            if cache_known else None,
        })

    statuses = Counter(p.status for p in pipes)
    durations = [
        (p.finished_at - p.started_at).total_seconds() * 1000
        for p in pipes if p.finished_at and p.started_at and p.status in ("completed", "failed", "input-required", "canceled")
    ]
    stops = Counter(s for s in (_stop_step(p.steps) for p in pipes if p.status != "completed") if s)
    top_stop = stops.most_common(1)
    pipeline = {
        "runs": len(pipes),
        "completed": statuses.get("completed", 0),
        "failed": statuses.get("failed", 0),
        "input_required": statuses.get("input-required", 0),
        "canceled": statuses.get("canceled", 0),
        "running": statuses.get("running", 0) + statuses.get("queued", 0),
        "completion_rate": rate_block(statuses.get("completed", 0), len(pipes)),
        "avg_ms": round(mean(durations)) if durations else None,
        "most_common_stop": {"step": top_stop[0][0], "runs": top_stop[0][1]} if top_stop else None,
    }

    research_hits = sum(1 for r in in_scope if r.agent_name == "lead_researcher" and r.cache_hit is True)
    persona_hits = sum(1 for r in in_scope if r.agent_name == "persona_builder" and r.cache_hit is True)
    saved = Counter()
    for key, n in RESEARCH_TYPICAL.items():
        saved[key] += research_hits * n
    for key, n in PERSONA_TYPICAL.items():
        saved[key] += persona_hits * n
    cache = {
        "research_hits": research_hits,
        "persona_hits": persona_hits,
        "credits_saved": dict(saved),
        "label": "estimated",
        "source": "Cache hits x typical credits per research (Apollo 1, Prospeo up to 3, Tavily 2) and per persona (Tavily 2).",
    }

    in_range_totals = credit_totals(runs, persona, prospeo_pipeline, scans, scope.start, scope.end)
    mtd = credit_totals(runs, persona, prospeo_pipeline, scans, scope.month_start, scope.end)
    providers = []
    for key in ("apollo", "prospeo", "tavily"):
        label, source = CREDIT_SOURCES[key]
        limit = _limit(key)
        providers.append({
            "provider": key,
            "used": in_range_totals[key],
            "month_to_date": mtd[key],
            "monthly_limit": limit,
            "remaining": max(limit - mtd[key], 0) if limit is not None else None,
            "limit_env": LIMIT_ENV[key],
            "label": label,
            "source": source,
        })
    provider_name = (os.getenv("LLM_PROVIDER") or "openrouter").strip().lower() or "openrouter"
    ai = {
        "provider": provider_name,
        "calls": {"value": in_range_totals["ai_calls"], "month_to_date": mtd["ai_calls"], "label": "estimated", "source": CREDIT_SOURCES["ai_calls"][1]},
        "tokens": {"value": in_range_totals["ai_tokens"], "month_to_date": mtd["ai_tokens"], "label": "estimated", "source": CREDIT_SOURCES["ai_tokens"][1]},
    }
    rate = _cost_per_million()
    if rate is not None:
        ai["cost"] = {
            "usd": round(in_range_totals["ai_tokens"] * rate / 1_000_000, 2),
            "text": f"about ${in_range_totals['ai_tokens'] * rate / 1_000_000:.2f} (rough estimate)",
            "label": "estimated",
            "source": "Estimated tokens x LLM_COST_PER_1M_TOKENS_USD.",
        }
    cur = period(data, scope.start, scope.end)
    total = in_range_totals["apollo"] + in_range_totals["prospeo"] + in_range_totals["tavily"]
    efficiency = {
        "credits_used": total,
        "per_contacted_lead": round(total / cur["contacted"], 2) if cur["contacted"] else None,
        "per_reply": round(total / cur["replies"], 2) if cur["replies"] else None,
        "contacted": cur["contacted"],
        "replies": cur["replies"],
        "note": "Apollo + Prospeo + Tavily credits in range. Shown only when the count is above 0.",
    }
    return envelope(
        data,
        agents=agent_rows,
        pipeline=pipeline,
        cache=cache,
        credits={"providers": providers, "ai": ai, "efficiency": efficiency,
                 "signal_scans": {"runs": sum(1 for s in scans if in_range(s.started_at, scope.start, scope.end)),
                                  "credits": sum(_int(s.credits_used) for s in scans if in_range(s.started_at, scope.start, scope.end))}},
    )


# ------------------------------------------------------------------ campaigns


async def campaigns(db: AsyncSession, scope: Scope) -> dict[str, Any]:
    data = await load(db, scope)
    runs = await _runs(db, data, scope.start)
    scans = await _scans(db, data, scope.start)
    signals = await _signal_rows(db, data, scope.start)
    persona = await _persona_tavily(db, data, scope.start)
    lead_campaign = {lid: lead.campaign_id for lid, lead in data.leads.items()}
    rows = []
    groups: dict[UUID | None, set[UUID]] = defaultdict(set)
    for lid, cid in lead_campaign.items():
        groups[cid].add(lid)
    ids = [cid for cid in data.campaigns if scope.campaign_id in (None, cid)]
    if scope.campaign_id is None and groups.get(None):
        ids.append(None)
    for cid in ids:
        members = groups.get(cid, set())
        cur = period(data, scope.start, scope.end, members)
        cohort = {lid for lid in members if in_range(data.leads[lid].created_at, scope.start, scope.end)}
        credits = 0
        for run in runs:
            if run.lead_id in members and run.agent_name == "lead_researcher":
                credits += _int(run.apollo_credits_used) + _int(run.prospeo_credits_used) + _int(run.tavily_credits_used)
        credits += sum(n for _when, n, lid in persona if lid in members)
        credits += sum(_int(s.credits_used) for s in scans if cid is not None and s.campaign_id == cid)
        rows.append({
            "campaign_id": str(cid) if cid else None,
            "name": data.campaigns[cid].name if cid else "No campaign",
            "status": data.campaigns[cid].status if cid else None,
            "demo": cid in data.demo_campaigns,
            "leads": len(cohort),
            "researched": sum(1 for lid in cohort if data.profiles.get(lid) and data.profiles[lid].researched),
            "contacted": cur["contacted"],
            "replied": rate_block(cur["replies"], cur["contacted"], low_n=GROUP_LOW_N),
            "meetings": cur["meetings"],
            "lost": sum(1 for lid in cohort if data.leads[lid].status == "lost"),
            "signals_approved": sum(1 for s in signals if s.status == "approved" and cid is not None and _uuid(s.campaign_id) == cid),
            "credits_used": {"value": credits, "label": "mixed",
                             "source": "Research, persona and signal-scan credits for this campaign's leads (Apollo estimated, Prospeo and Tavily exact)."},
        })
    rows.sort(key=lambda r: (-r["contacted"], -r["leads"], r["name"].lower()))
    return envelope(data, campaigns=rows, note="Leads, researched and lost count leads added in range; contacted and replied follow the reply-rate cohort. "
                    "Pipeline contact searches are not split by campaign (see the Credits tab).")


# ------------------------------------------------------------------ messages


def _reply_attribution(data: Data) -> dict[UUID, int]:
    """message id -> replies that came after it and before the lead's next sent email."""
    sent_by_lead: dict[UUID, list[Any]] = defaultdict(list)
    for message in data.mode_sent():
        sent_by_lead[message.lead_id].append(message)
    hits: Counter = Counter()
    for lid, times in data.inbound.items():
        sends = sorted(sent_by_lead.get(lid, []), key=lambda m: m.sent_at)
        for when in times:
            latest = None
            for message in sends:
                if message.sent_at <= when:
                    latest = message
            if latest is not None:
                hits[latest.id] += 1
    return hits


async def messages(db: AsyncSession, scope: Scope) -> dict[str, Any]:
    data = await load(db, scope)
    sent = [m for m in data.mode_sent() if in_range(m.sent_at, scope.start, scope.end)]
    first = data.first_sends()
    contacted = {lid for lid, when in first.items() if in_range(when, scope.start, scope.end)}

    # Writer angles: the writer saves its drafts and its run in one transaction (identical created_at).
    angle_rows = (
        await db.execute(
            select(AgentRun.lead_id, AgentRun.created_at, AgentRun.output["angles"].label("angles"))
            .where(AgentRun.user_id == scope.user_id, AgentRun.agent_name == "message_writer", AgentRun.status == "completed")
        )
    ).all()
    angles = {(r.lead_id, r.created_at): r.angles for r in angle_rows}

    initial = [m for m in sent if int(m.step or 0) == 0 and m.variant in ("A", "B", "C")]
    variants = []
    blocks = {}
    for letter in ("A", "B", "C"):
        items = [m for m in initial if m.variant == letter]
        tracked = [m for m in items if is_tracked(m)]
        leads = {m.lead_id for m in items}
        approaches = Counter()
        for m in items:
            lead = data.leads.get(m.lead_id)
            label = _approach(angles.get((m.lead_id, m.created_at)), letter, [lead.company_name, lead.contact_name] if lead else [])
            approaches[label or "not recorded"] += 1
        block = rate_block(len(leads & data.replied_leads), len(leads))
        blocks[letter] = block
        variants.append({
            "variant": letter,
            "approaches": [{"name": name, "count": n} for name, n in approaches.most_common(3)],
            "sent": len(items),
            "tracked": len(tracked),
            "delivery_rate": rate_block(sum(1 for m in tracked if is_delivered(m)), len(tracked)) if tracked else None,
            "open_rate": rate_block(sum(1 for m in tracked if is_opened(m)), len(tracked)) if tracked else None,
            "reply_rate": block,
        })
    winner = None
    for letter, block in blocks.items():
        others = [b for other, b in blocks.items() if other != letter and b["denominator"] > 0]
        if others and all(compare_rates(block, other) == "a_better" for other in others):
            winner = letter
    verdict = {"winner": winner, "text": f"Variant {winner} is ahead" if winner else NO_WINNER,
               "rule": "A winner needs at least 20 leads in each variant and 95% intervals that do not overlap."}

    attributed = _reply_attribution(data)
    by_step = []
    for step in sorted({int(m.step or 0) for m in sent}):
        items = [m for m in sent if int(m.step or 0) == step]
        by_step.append({
            "step": step,
            "label": "Initial email" if step == 0 else f"Follow-up {step}",
            "sent": len(items),
            "replies": sum(1 for m in items if attributed.get(m.id)),
            "reply_rate": rate_block(sum(1 for m in items if attributed.get(m.id)), len(items), low_n=GROUP_LOW_N),
        })
    by_channel = []
    for channel in sorted({m.channel or "email" for m in sent}):
        items = [m for m in sent if (m.channel or "email") == channel]
        leads = {m.lead_id for m in items} & contacted
        by_channel.append({"channel": channel, "sent": len(items),
                           "reply_rate": rate_block(len(leads & data.replied_leads), len(leads), low_n=GROUP_LOW_N)})

    hours = []
    for lid in contacted & data.replied_leads:
        after = [t for t in data.inbound.get(lid, []) if t >= first[lid]]
        if after:
            hours.append((after[0] - first[lid]).total_seconds() / 3600)
    time_to_reply = {
        "n": len(hours),
        "median_hours": round(percentile(hours, 50), 1) if hours else None,
        "mean_hours": round(mean(hours), 1) if hours else None,
        "note": "First logged reply minus first sent email, for contacted leads with a logged reply.",
    }

    quality = {}
    for key, label, test in (("initial", "Initial emails", lambda s: s == 0), ("followups", "Follow-ups", lambda s: s > 0)):
        drafts = [
            m for m in data.messages
            if is_email(m) and m.direction == "outbound" and in_range(m.created_at, scope.start, scope.end) and test(int(m.step or 0))
        ]
        recorded = [m for m in drafts if isinstance(m.meta, dict) and m.meta.get("quality_passed") is not None]
        unverified = sum(
            1 for m in recorded
            if any(str(issue).startswith(UNVERIFIED_CLAIM) for issue in (m.meta.get("quality_issues") or []))
        )
        quality[key] = {
            "label": label,
            "drafts": len(drafts),
            "recorded": len(recorded),
            "passed": rate_block(sum(1 for m in recorded if m.meta.get("quality_passed") is True), len(recorded)) if recorded else None,
            "unverified_claims": rate_block(unverified, len(recorded)) if recorded else None,
            "note": None if recorded else "not recorded: no drafts in range with a quality check result.",
        }
    return envelope(
        data,
        variants=variants,
        verdict=verdict,
        by_step=by_step,
        by_channel=by_channel,
        time_to_reply=time_to_reply,
        writer_quality=quality,
        note="Variant reply rates are lead level: the lead replied at any point after its initial email.",
    )


# ------------------------------------------------------------------ scoring


def _fit_bucket(score: Any) -> str:
    fit = score.get("overall_fit") if isinstance(score, dict) else None
    try:
        value = float(fit)
    except (TypeError, ValueError):
        return "not scored"
    return "1-4" if value < 5 else "5-7" if value < 8 else "8-10"


async def scoring(db: AsyncSession, scope: Scope) -> dict[str, Any]:
    data = await load(db, scope, scoring=True)
    first = data.first_sends()
    contacted = {lid for lid, when in first.items() if in_range(when, scope.start, scope.end)}
    initial_meta: dict[UUID, dict] = {}
    for m in data.mode_sent():
        if int(m.step or 0) == 0 and isinstance(m.meta, dict):
            initial_meta[m.lead_id] = m.meta

    def groups(key_of) -> list[dict[str, Any]]:
        members: dict[str, set[UUID]] = defaultdict(set)
        for lid in contacted:
            members[key_of(lid)].add(lid)
        return [
            {"group": name, "contacted": len(ids), "reply_rate": rate_block(len(ids & data.replied_leads), len(ids), low_n=GROUP_LOW_N)}
            for name, ids in sorted(members.items(), key=lambda kv: (-len(kv[1]), kv[0]))
        ]

    def relevance(lid: UUID) -> str:
        profile = data.profiles.get(lid)
        if profile is None:
            return "unknown"
        raw = {"contacts_found": profile.contacts_found, "primary_contact": profile.primary_contact}
        return _contact_scores(raw, (data.leads[lid].contact_email or "").strip().lower())[0]

    def fit(lid: UUID) -> str:
        profile = data.profiles.get(lid)
        return _fit_bucket(profile.persona_score if profile else None)

    tables = [
        {"key": "contact_relevance", "label": "Contact relevance", "rows": groups(relevance)},
        {"key": "persona_fit", "label": "Persona fit score", "rows": groups(fit)},
        {"key": "signal_strength", "label": "Signal strength", "rows": groups(lambda lid: data.leads[lid].signal_strength or "no signal")},
        {"key": "signal_type", "label": "Signal type", "rows": groups(lambda lid: data.leads[lid].signal_type or "no signal")},
        {"key": "playbook", "label": "Playbook", "rows": groups(lambda lid: "attached" if initial_meta.get(lid, {}).get("playbook") else "none")},
    ]
    return envelope(data, note=SCORING_NOTE, contacted=len(contacted), tables=tables)


# ------------------------------------------------------------------ signals


async def signals(db: AsyncSession, scope: Scope) -> dict[str, Any]:
    data = await load(db, scope)
    rows = [s for s in await _signal_rows(db, data, scope.start) if in_range(s.detected_at, scope.start, scope.end)]
    scans = [s for s in await _scans(db, data, scope.start) if in_range(s.started_at, scope.start, scope.end)]
    status = Counter(s.status for s in rows)
    contacted_any = {m.lead_id for m in data.mode_sent()}

    def table(attr: str) -> list[dict[str, Any]]:
        out = []
        for name in sorted({getattr(s, attr) or "unknown" for s in rows}):
            items = [s for s in rows if (getattr(s, attr) or "unknown") == name]
            approved = [s for s in items if s.status == "approved"]
            decided = [s for s in items if s.status in ("approved", "dismissed")]
            leads = {s.lead_id for s in approved if s.lead_id in data.leads}
            contacted = leads & contacted_any
            out.append({
                "group": name,
                "found": len(items),
                "approved": len(approved),
                "approval_rate": rate_block(len(approved), len(decided), low_n=GROUP_LOW_N),
                "contacted": rate_block(len(contacted), len(leads), low_n=GROUP_LOW_N),
                "replied": rate_block(len(contacted & data.replied_leads), len(contacted), low_n=GROUP_LOW_N),
            })
        return out

    approved_leads = {s.lead_id for s in rows if s.status == "approved" and s.lead_id in data.leads}
    contacted = approved_leads & contacted_any
    funnel_rows = [
        {"key": "found", "label": "Found", "count": len(rows)},
        {"key": "approved", "label": "Approved", "count": status.get("approved", 0)},
        {"key": "contacted", "label": "Contacted", "count": len(contacted)},
        {"key": "replied", "label": "Replied", "count": len(contacted & data.replied_leads)},
    ]
    return envelope(
        data,
        found=len(rows),
        approved=status.get("approved", 0),
        dismissed=status.get("dismissed", 0),
        pending=status.get("new", 0),
        approval_rate=rate_block(status.get("approved", 0), status.get("approved", 0) + status.get("dismissed", 0)),
        funnel=funnel_rows,
        by_type=table("signal_type"),
        by_strength=table("signal_strength"),
        scans={"runs": len(scans), "failed": sum(1 for s in scans if s.status == "failed"),
               "credits": sum(_int(s.credits_used) for s in scans), "label": "exact",
               "source": "Tavily searches counted by each signal scan."},
        note="Approval rate = approved / (approved + dismissed). Contacted counts approved signals whose lead was emailed in this mode.",
    )


# ------------------------------------------------------------------ activity


async def activity(db: AsyncSession, user_id: UUID, include_demo: bool = False, limit: int = 20) -> dict[str, Any]:
    demo_campaigns = set(
        (await db.scalars(select(Campaign.id).where(Campaign.user_id == user_id, Campaign.name.startswith(DEMO_PREFIX)))).all()
    )

    def lead_ok(lead: Any) -> bool:
        return include_demo or lead is None or lead.campaign_id not in demo_campaigns

    events: list[dict[str, Any]] = []

    def add(kind: str, text_: str, when: datetime | None, lead_id: UUID | None) -> None:
        if when is not None:
            events.append({"type": kind, "text": text_, "at": when.isoformat(), "lead_id": str(lead_id) if lead_id else None})

    sent = (
        await db.execute(
            select(Message.lead_id, Message.step, Message.send_mode, Message.sent_at, Lead)
            .join(Lead, Lead.id == Message.lead_id)
            .where(Message.user_id == user_id, Message.channel == "email", Message.direction == "outbound", Message.sent_at.is_not(None),
                   Message.status.in_(SENT_STATUSES))
            .order_by(Message.sent_at.desc()).limit(limit * 2)
        )
    ).all()
    for row in sent:
        if (row.send_mode == "demo" or not lead_ok(row.Lead)) and not include_demo:
            continue
        what = "Email sent" if int(row.step or 0) == 0 else f"Follow-up {row.step} sent"
        suffix = " (test mode)" if row.send_mode not in ("live", "demo") else ""
        add("email_sent", f"{what} to {_names(row.Lead)}{suffix}", row.sent_at, row.lead_id)

    replies = (
        await db.execute(
            select(Message.lead_id, Message.created_at, Message.replied_at, Message.meta, Lead)
            .join(Lead, Lead.id == Message.lead_id)
            .where(Message.user_id == user_id, Message.direction == "inbound")
            .order_by(Message.created_at.desc()).limit(limit)
        )
    ).all()
    for row in replies:
        if not lead_ok(row.Lead):
            continue
        analysis = row.meta.get("reply_analysis") if isinstance(row.meta, dict) else None
        intent = analysis.get("intent") if isinstance(analysis, dict) else None
        tail = f" ({str(intent).replace('_', ' ')})" if intent else ""
        add("reply", f"Reply logged from {_names(row.Lead)}{tail}", row.replied_at or row.created_at, row.lead_id)

    leads = (await db.scalars(select(Lead).where(Lead.user_id == user_id).order_by(Lead.created_at.desc()).limit(limit))).all()
    for lead in leads:
        if lead_ok(lead):
            add("lead_added", f"Lead added: {lead.company_name}", lead.created_at, lead.id)

    research = (
        await db.execute(
            select(AgentRun.lead_id, AgentRun.created_at, AgentRun.input["demo"].label("demo"), Lead)
            .join(Lead, Lead.id == AgentRun.lead_id)
            .where(AgentRun.user_id == user_id, AgentRun.agent_name == "lead_researcher", AgentRun.status == "completed")
            .order_by(AgentRun.created_at.desc()).limit(limit)
        )
    ).all()
    for row in research:
        if lead_ok(row.Lead) and (include_demo or not _demo_flag(row.demo)):
            add("research", f"Research finished for {row.Lead.company_name}", row.created_at, row.lead_id)

    found = (
        await db.execute(
            select(Signal.lead_id, Signal.company_name, Signal.signal_type, Signal.detected_at, Signal.raw_data["demo"].label("demo"))
            .where(Signal.user_id == user_id).order_by(Signal.detected_at.desc()).limit(limit)
        )
    ).all()
    for row in found:
        if include_demo or not _demo_flag(row.demo):
            add("signal", f"Signal found: {row.company_name} ({str(row.signal_type).replace('_', ' ')})", row.detected_at, row.lead_id)

    runs = (
        await db.execute(
            select(PipelineRun.lead_id, PipelineRun.status, PipelineRun.trigger, PipelineRun.finished_at, PipelineRun.created_at, Lead)
            .join(Lead, Lead.id == PipelineRun.lead_id)
            .where(PipelineRun.user_id == user_id)
            .order_by(PipelineRun.created_at.desc()).limit(limit)
        )
    ).all()
    labels = {"completed": "finished", "failed": "failed", "input-required": "needs your input", "canceled": "was canceled",
              "running": "is running", "queued": "is queued"}
    for row in runs:
        if (row.trigger == "demo" and not include_demo) or not lead_ok(row.Lead):
            continue
        add("pipeline", f"Pipeline {labels.get(row.status, row.status)} for {row.Lead.company_name}",
            row.finished_at or row.created_at, row.lead_id)

    reports = (
        await db.execute(
            select(LossReport.lead_id, LossReport.primary_reason, LossReport.analyzed_at, Lead)
            .join(Lead, Lead.id == LossReport.lead_id)
            .where(LossReport.user_id == user_id, LossReport.status == "completed", LossReport.sample.is_(False))
            .order_by(LossReport.analyzed_at.desc()).limit(limit)
        )
    ).all()
    for row in reports:
        if lead_ok(row.Lead):
            reason = str(row.primary_reason or "unknown").replace("_", " ")
            add("loss_report", f"Loss report for {row.Lead.company_name}: {reason}", row.analyzed_at, row.lead_id)

    events.sort(key=lambda e: e["at"], reverse=True)
    return {"items": events[:limit], "generated_at": datetime.now(UTC).isoformat(), "cached": False}


# ------------------------------------------------------------------ agent cards


async def agent_status(db: AsyncSession, user_id: UUID, include_demo: bool = False) -> dict[str, Any]:
    now = datetime.now(UTC)
    day_ago = now - timedelta(hours=24)
    demo = AgentRun.input["demo"].as_string()
    not_demo = or_(demo.is_(None), demo != "true") if not include_demo else true()
    last = dict(
        (await db.execute(
            select(AgentRun.agent_name, func.max(AgentRun.created_at)).where(AgentRun.user_id == user_id, not_demo)
            .group_by(AgentRun.agent_name)
        )).all()
    )
    recent = (
        await db.execute(
            select(AgentRun.agent_name, AgentRun.status, func.count())
            .where(AgentRun.user_id == user_id, AgentRun.created_at >= day_ago, not_demo)
            .group_by(AgentRun.agent_name, AgentRun.status)
        )
    ).all()
    running_rows = set(
        (await db.scalars(
            select(AgentRun.agent_name).where(
                AgentRun.user_id == user_id, AgentRun.status == "running", AgentRun.created_at >= now - RUNNING_FRESH
            )
        )).all()
    )
    pipeline_agents = set(
        (await db.scalars(
            select(PipelineRun.current_agent).where(
                PipelineRun.user_id == user_id, PipelineRun.status == "running", PipelineRun.current_agent.is_not(None)
            )
        )).all()
    )
    scanning = await db.scalar(
        select(func.count()).select_from(SignalScan).where(
            SignalScan.user_id == user_id, SignalScan.status == "running", SignalScan.started_at >= now - RUNNING_FRESH
        )
    )
    counts: dict[str, Counter] = defaultdict(Counter)
    for name, status, n in recent:
        counts[name][status] += n
    items = {}
    for name in CARD_AGENTS:
        c = counts.get(name, Counter())
        done, failed = c.get("completed", 0), c.get("failed", 0)
        running = name in running_rows or name in pipeline_agents or (name == "signal_watcher" and bool(scanning))
        items[name] = {
            "agent": name,
            "running": running,
            "last_run": last[name].isoformat() if last.get(name) else None,
            "runs_24h": sum(c.values()),
            "success_24h": rate_block(done, done + failed, low_n=GROUP_LOW_N),
        }
    return {"agents": items, "generated_at": now.isoformat(), "cached": False}
