"""Dev-only demo data for the Analytics page (Feature 20).

Every row carries a marker so it can be filtered out and removed without touching real data:
- campaign name starts with "[DEMO]" (its leads and their profiles go with it)
- messages: send_mode "demo"
- agent_runs: input {"demo": true}
- signals: raw_data {"demo": true, "sample": true}
- pipeline_runs: trigger "demo"

Nothing here sends email, calls an AI model, or runs a hook (Slack, HubSpot, sequences).
Company names are made up and contact addresses use the reserved .example domain.
"""

from __future__ import annotations

import random
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import delete, func, or_, select

from database.connection import AsyncSessionLocal
from database.models import AgentRun, Campaign, Lead, LeadProfile, Message, PipelineRun, Signal, SignalScan
from services.analytics.queries import DEMO_PREFIX

CAMPAIGN_NAME = f"{DEMO_PREFIX} SaaS Founders Outbound"
SEED = 42
DAYS = 60
LEADS = 48
CONTACTED = 38
REPLY_TARGET = {"A": 0.09, "B": 0.14, "C": 0.11}
APPROACHES = {"A": "Signal-led opener", "B": "Peer proof point", "C": "Short direct question"}
INTENTS = ("interested", "interested", "asks_for_info", "objection", "not_now")
REPLY_TEXT = {
    "interested": "Thanks for reaching out. This is timely for us, happy to talk next week.",
    "asks_for_info": "Can you send a short overview and pricing before we set up a call?",
    "objection": "We already have a process for this, not sure it is a priority right now.",
    "not_now": "Not the right time, maybe check back next quarter.",
}
PREFIXES = ("North", "Bright", "Clear", "Rapid", "Blue", "Quiet", "Summit", "Harbor", "Pine", "Atlas", "Nova", "Cedar")
SUFFIXES = ("Ledger", "Stack", "Loop", "Signal", "Desk", "Metrics", "Flow", "Base", "Works", "Pilot")
FIRST = ("Sam", "Alex", "Jordan", "Taylor", "Riley", "Casey", "Morgan", "Jamie", "Avery", "Quinn", "Drew", "Rowan")
LAST = ("Reed", "Hale", "Park", "Stone", "Lane", "Brooks", "Ward", "Ellis", "Cole", "Frost", "Shaw", "Vale")
TITLES = (("CEO & Co-founder", "ideal"), ("Founder", "ideal"), ("Head of Sales", "acceptable"),
          ("VP Growth", "acceptable"), ("Operations Manager", "fallback"))
INDUSTRIES = ("B2B SaaS", "Developer tools", "Fintech", "HR tech", "Analytics")
SIZES = ("11-50", "51-200", "201-500")
STEP_ORDER = ("research_company", "find_contacts", "choose_contact", "build_persona", "write_message")
STEP_AGENT = {"research_company": "lead_researcher", "find_contacts": "contact_finder", "choose_contact": "orchestrator",
              "build_persona": "persona_builder", "write_message": "message_writer"}
STEP_LABEL = {"research_company": "Research company", "find_contacts": "Find contacts", "choose_contact": "Choose contact",
              "build_persona": "Build persona", "write_message": "Write message"}


class DemoExists(Exception):
    pass


async def has_demo(db, user_id: UUID) -> bool:
    campaign = await db.scalar(
        select(func.count()).select_from(Campaign).where(Campaign.user_id == user_id, Campaign.name.startswith(DEMO_PREFIX))
    )
    messages = await db.scalar(
        select(func.count()).select_from(Message).where(Message.user_id == user_id, Message.send_mode == "demo")
    )
    return bool(campaign or messages)


async def seed_demo(user_id: UUID, now: datetime | None = None) -> dict[str, int]:
    rng = random.Random(SEED)
    now = now or datetime.now(UTC)
    counts = {"campaigns": 1, "leads": 0, "lead_profiles": 0, "messages": 0, "agent_runs": 0, "signals": 0,
              "pipeline_runs": 0, "signal_scans": 0}

    def at(days_ago: float) -> datetime:
        return now - timedelta(days=days_ago)

    def clamp(when: datetime) -> datetime | None:
        return when if when < now - timedelta(minutes=5) else None

    async with AsyncSessionLocal() as db:
        if await has_demo(db, user_id):
            raise DemoExists("Demo data already exists. Remove it first.")
        campaign = Campaign(
            id=uuid4(), user_id=user_id, name=CAMPAIGN_NAME, status="active",
            description="Demo data for the Analytics page. Remove it from Analytics.",
            icp_description="Seed to Series B SaaS founders", created_at=at(DAYS + 1), updated_at=at(DAYS + 1),
        )
        db.add(campaign)
        rows: list[Any] = [campaign]

        def add(row: Any, key: str) -> Any:
            rows.append(row)
            counts[key] += 1
            return row

        def run(lead: Lead | None, agent: str, when: datetime, status: str, output: dict | None,
                duration: int, tokens: int | None, extra_input: dict | None = None) -> None:
            add(AgentRun(
                id=uuid4(), user_id=user_id, lead_id=lead.id if lead else None, agent_name=agent, status=status,
                input={"demo": True, **(extra_input or {})}, output=output, duration_ms=duration, tokens_used=tokens,
                error="Demo failure: provider timed out" if status == "failed" else None, created_at=when,
            ), "agent_runs")

        # ---- leads: indexes 0..37 get emailed, 38..43 researched only, 44..47 new
        variants = (["A", "B", "C"] * 13)[:CONTACTED]
        rng.shuffle(variants)
        names_used: set[str] = set()
        leads: list[tuple[Lead, dict[str, Any]]] = []
        for index in range(LEADS):
            while True:
                company = f"{rng.choice(PREFIXES)}{rng.choice(SUFFIXES)}"
                if company not in names_used:
                    names_used.add(company)
                    break
            first, last = rng.choice(FIRST), rng.choice(LAST)
            title, relevance = rng.choice(TITLES)
            domain = f"{company.lower()}.example"
            created = at(rng.uniform(3, DAYS))
            has_signal = rng.random() < 0.6
            info = {"contacted": index < CONTACTED, "variant": variants[index] if index < CONTACTED else None,
                    "researched": index < 44, "relevance": relevance, "created": created, "domain": domain}
            lead = Lead(
                id=uuid4(), user_id=user_id, campaign_id=campaign.id, company_name=company, company_domain=domain,
                company_size=rng.choice(SIZES), industry=rng.choice(INDUSTRIES), country="United States",
                contact_name=f"{first} {last}" if index < 44 else None, contact_title=title if index < 44 else None,
                contact_email=f"{first.lower()}@{domain}" if index < 44 else None,
                status="new", signal_type=rng.choice(("funding", "hiring", "news")) if has_signal else None,
                signal_strength=rng.choice(("high", "medium", "low")) if has_signal else None,
                notes="Demo lead", created_at=created, updated_at=created,
            )
            add(lead, "leads")
            leads.append((lead, info))

        # ---- research, contacts, persona, writer runs and profiles
        for lead, info in leads:
            if not info["researched"]:
                continue
            t = info["created"] + timedelta(minutes=rng.uniform(2, 90))
            cache_hit = rng.random() < 0.2
            failed = rng.random() < 0.06
            credits = {"apollo_credits_used": 0, "prospeo_credits_used": 0, "tavily_credits_used": 0} if cache_hit else {
                "apollo_credits_used": 1, "prospeo_credits_used": rng.choice((1, 2, 3)), "tavily_credits_used": 2}
            if failed:
                run(lead, "lead_researcher", t - timedelta(minutes=1), "failed", None, rng.randint(30_000, 90_000), 0,
                    {"domain": info["domain"]})
            run(lead, "lead_researcher", t, "completed",
                {"company_name": lead.company_name, "contacts_found": 3, "cache_hit": cache_hit, **credits},
                rng.randint(1_500, 4_000) if cache_hit else rng.randint(18_000, 70_000), 0 if cache_hit else 1000,
                {"domain": info["domain"]})
            if rng.random() < 0.4:
                run(lead, "contact_finder", t + timedelta(minutes=1), "completed", {"contacts": 3},
                    rng.randint(2_000, 9_000), None)
            contacts = [{"name": lead.contact_name, "title": lead.contact_title, "email": lead.contact_email,
                         "relevance": info["relevance"], "fit_score": rng.randint(5, 10)}]
            fit = max(1, min(10, round(rng.gauss(6.8, 1.8))))
            persona_cache = rng.random() < 0.2
            persona_time = t + timedelta(minutes=rng.uniform(3, 30))
            add(LeadProfile(
                id=uuid4(), lead_id=lead.id,
                raw_enrichment={"demo": True, "contacts_found": contacts, "primary_contact": contacts[0], **credits},
                persona_profile={"demo": True, "persona_score": {"overall_fit": fit}, "recommended_channel": "email",
                                 "built_at": persona_time.isoformat(), "tavily_credits_used": 0 if persona_cache else 2},
                cached_at=t,
            ), "lead_profiles")
            if rng.random() < 0.06:
                run(lead, "persona_builder", persona_time - timedelta(minutes=1), "failed", None, rng.randint(20_000, 60_000), 0)
            run(lead, "persona_builder", persona_time, "completed",
                {"cache_hit": persona_cache, "overall_fit_score": fit, "tavily_result_count": 0 if persona_cache else 6},
                rng.randint(1_000, 3_000) if persona_cache else rng.randint(12_000, 45_000), 0 if persona_cache else 1000)
            info["draft_at"] = persona_time + timedelta(minutes=rng.uniform(2, 60))
            lead.status = "ready"

        # ---- emails, follow-ups and replies
        by_variant: dict[str, list[tuple[Lead, dict]]] = {"A": [], "B": [], "C": []}
        for lead, info in leads:
            if info["contacted"]:
                by_variant[info["variant"]].append((lead, info))
        repliers: set[UUID] = set()
        for letter, items in by_variant.items():
            k = max(1, round(REPLY_TARGET[letter] * len(items)))
            for lead, _info in rng.sample(items, k):
                repliers.add(lead.id)
        meeting_ids = set(rng.sample(sorted(repliers, key=str), 2))
        bounced_ids = set(rng.sample([lead.id for lead, info in leads if info["contacted"] and lead.id not in repliers], 2))
        lost_pool = [lead.id for lead, info in leads if info["contacted"] and lead.id not in repliers | bounced_ids]
        lost_ids = set(rng.sample(lost_pool, 4))

        def email(lead: Lead, info: dict, step: int, sent: datetime, variant: str | None) -> Message:
            bounced = lead.id in bounced_ids and step == 0
            opened = not bounced and rng.random() < 0.5
            clicked = opened and rng.random() < 0.16
            delivered = None if bounced else sent + timedelta(seconds=rng.randint(5, 90))
            opened_at = clamp(sent + timedelta(hours=rng.uniform(0.2, 30))) if opened else None
            clicked_at = clamp(opened_at + timedelta(minutes=rng.uniform(1, 40))) if clicked and opened_at else None
            issues = ["Unverified claim: a customer figure was not in the research"] if rng.random() < 0.1 else []
            meta = {"demo": True, "quality_passed": not issues, "quality_issues": issues,
                    "angle_used": APPROACHES.get(variant or "", "Gentle follow-up")}
            if rng.random() < 0.5:
                meta["playbook"] = {"id": "demo-playbook", "title": "Demo playbook"}
            status = "bounced" if bounced else "clicked" if clicked_at else "opened" if opened_at else "delivered"
            last_event = "email.bounced" if bounced else "email.clicked" if clicked_at else "email.opened" if opened_at else "email.delivered"
            message = Message(
                id=uuid4(), lead_id=lead.id, campaign_id=lead.campaign_id, user_id=user_id, channel="email",
                direction="outbound", subject=f"Quick idea for {lead.company_name}" if step == 0 else f"Re: Quick idea for {lead.company_name}",
                body="Demo email body.", status=status, sent_at=sent, variant=variant, sent_to=lead.contact_email,
                send_mode="demo", step=step, meta=meta, created_at=info.get("draft_at", sent) if step == 0 else sent,
                delivered_at=delivered, opened_at=opened_at, clicked_at=clicked_at,
                bounced_at=sent + timedelta(seconds=30) if bounced else None,
                bounce_type="hard" if bounced else None, open_count=(rng.randint(1, 3) if opened_at else 0),
                click_count=1 if clicked_at else 0, last_event_type=last_event,
                last_event_at=clicked_at or opened_at or delivered or sent,
            )
            add(message, "messages")
            return message

        for lead, info in leads:
            if not info["contacted"]:
                continue
            draft_at = info["draft_at"]
            variant = info["variant"]
            run(lead, "message_writer", draft_at, "completed",
                {"angles": [APPROACHES["A"], APPROACHES["B"], APPROACHES["C"]], "variants_generated": 3,
                 "recommended_variant": variant}, rng.randint(9_000, 35_000), rng.randint(2_200, 3_200))
            sent = clamp(draft_at + timedelta(hours=rng.uniform(1, 40)))
            if sent is None:
                sent = now - timedelta(hours=2)
            email(lead, info, 0, sent, variant)
            lead.status = "outreach_sent"
            last_sent = sent
            reply_after_step = 0 if rng.random() < 0.7 else 1
            if lead.id not in bounced_ids:
                for step, chance, gap in ((1, 0.35, 3), (2, 0.15 / 0.35, 4)):
                    if lead.id in repliers and reply_after_step < step:
                        break
                    follow = clamp(last_sent + timedelta(days=gap, hours=rng.uniform(0, 6)))
                    if follow is None or rng.random() >= chance:
                        break
                    email(lead, info, step, follow, None)
                    last_sent = follow
            if lead.id in repliers:
                intent = "interested" if lead.id in meeting_ids else rng.choice(INTENTS)
                replied = clamp(last_sent + timedelta(hours=rng.uniform(2, 60))) or now - timedelta(minutes=30)
                add(Message(
                    id=uuid4(), lead_id=lead.id, campaign_id=lead.campaign_id, user_id=user_id, channel="email",
                    direction="inbound", subject=f"Re: Quick idea for {lead.company_name}", body=REPLY_TEXT[intent],
                    status="replied", replied_at=replied, created_at=replied, send_mode="demo", step=0,
                    meta={"demo": True, "reply_analysis": {"intent": intent}},
                ), "messages")
                lead.status = "meeting_booked" if lead.id in meeting_ids else "replied"
            elif lead.id in lost_ids:
                lead.status = "lost"
            lead.updated_at = last_sent

        # Drafted but not sent (researched leads 38..43)
        for lead, info in leads[CONTACTED:44]:
            if rng.random() < 0.5 and info.get("draft_at"):
                run(lead, "message_writer", info["draft_at"], "completed",
                    {"angles": [APPROACHES["A"], APPROACHES["B"], APPROACHES["C"]], "variants_generated": 3},
                    rng.randint(9_000, 35_000), rng.randint(2_200, 3_200))
                add(Message(
                    id=uuid4(), lead_id=lead.id, campaign_id=lead.campaign_id, user_id=user_id, channel="email",
                    direction="outbound", subject=f"Quick idea for {lead.company_name}", body="Demo draft.",
                    status="draft", variant="A", send_mode="demo", step=0, created_at=info["draft_at"],
                    meta={"demo": True, "quality_passed": True, "quality_issues": []},
                ), "messages")
        for lead, _info in leads[44:46]:
            lead.status = "researching"

        # ---- signals (about 9 approved) and scans
        signal_leads = [lead for lead, info in leads if lead.signal_type][:9]
        for index in range(20):
            approved = index < 9 and index < len(signal_leads)
            lead = signal_leads[index] if approved else None
            status = "approved" if approved else "dismissed" if index < 15 else "new"
            company = lead.company_name if lead else f"{rng.choice(PREFIXES)}{rng.choice(SUFFIXES)} Labs"
            kind = lead.signal_type if lead else rng.choice(("funding", "hiring", "news"))
            strength = lead.signal_strength if lead else rng.choice(("high", "medium", "low"))
            detected = (lead.created_at - timedelta(hours=rng.uniform(1, 20))) if lead else at(rng.uniform(1, DAYS))
            add(Signal(
                id=uuid4(), user_id=user_id, company_name=company, company_domain=f"{company.lower().replace(' ', '')}.example",
                signal_type=kind, signal_strength=strength, trigger_reason=f"Demo {kind} signal",
                raw_data={"demo": True, "sample": True}, processed=approved, lead_id=lead.id if lead else None,
                detected_at=detected, campaign_id=campaign.id, status=status, fit_score=rng.randint(45, 92),
                fit_reason="Demo signal", evidence_url=None,
            ), "signals")
        for index in range(4):
            started = at(rng.uniform(1, DAYS))
            failed = index == 3
            add(SignalScan(
                id=uuid4(), user_id=user_id, campaign_id=campaign.id, trigger="auto", status="failed" if failed else "completed",
                started_at=started, finished_at=started + timedelta(seconds=rng.randint(20, 80)), queries=["demo"],
                results_count=0 if failed else 12, candidates_count=0 if failed else 6, created_count=0 if failed else 5,
                credits_used=rng.randint(3, 6), error="Demo scan failure" if failed else None,
            ), "signal_scans")
            run(None, "signal_watcher", started, "failed" if failed else "completed",
                {"created": 0 if failed else 5, "credits_used": 4}, rng.randint(20_000, 80_000), 1000,
                {"campaign_id": str(campaign.id), "trigger": "auto"})

        # ---- pipeline runs with varied outcomes
        outcomes = ["completed"] * 9 + ["failed"] * 3 + ["input-required"] * 2 + ["canceled"]
        researched = [lead for lead, info in leads if info["researched"]]
        for index, outcome in enumerate(outcomes):
            lead = researched[index]
            started = lead.created_at + timedelta(minutes=1)
            stop = {"completed": None, "failed": rng.choice(("research_company", "build_persona")),
                    "input-required": "choose_contact", "canceled": "build_persona"}[outcome]
            steps, clock, halted = [], started, False
            for step in STEP_ORDER:
                ms = rng.randint(1_000, 40_000)
                if halted:
                    status = "not_run"
                elif step == stop:
                    status = "input-required" if outcome == "input-required" else "failed" if outcome == "failed" else "not_run"
                    halted = True
                else:
                    status = "done"
                steps.append({"step": step, "agent": STEP_AGENT[step], "label": STEP_LABEL[step], "status": status,
                              "reason": None, "error": "Demo failure" if status == "failed" else None, "summary": None,
                              "started_at": clock.isoformat() if status != "not_run" else None,
                              "finished_at": (clock + timedelta(milliseconds=ms)).isoformat() if status != "not_run" else None,
                              "duration_ms": ms if status != "not_run" else None})
                if status != "not_run":
                    clock += timedelta(milliseconds=ms)
            add(PipelineRun(
                id=uuid4(), user_id=user_id, lead_id=lead.id, campaign_id=campaign.id, trigger="demo", status=outcome,
                start_at="research_company", current_agent=None, steps=steps, summary=f"Demo run {outcome}",
                error="Demo failure" if outcome == "failed" else None, created_at=started, started_at=started,
                finished_at=clock,
            ), "pipeline_runs")

        # No ORM relationships between these models, so insert parents first.
        for model in (Campaign, Lead, LeadProfile, Signal, SignalScan, PipelineRun, Message, AgentRun):
            db.add_all([row for row in rows if type(row) is model])
            await db.flush()
        await db.commit()
    return counts


async def remove_demo(user_id: UUID) -> dict[str, int]:
    """Delete every demo row for this user by its marker. Real rows are never matched."""
    async with AsyncSessionLocal() as db:
        demo_campaigns = list(
            (await db.scalars(select(Campaign.id).where(Campaign.user_id == user_id, Campaign.name.startswith(DEMO_PREFIX)))).all()
        )
        demo_leads = (
            list((await db.scalars(select(Lead.id).where(Lead.user_id == user_id, Lead.campaign_id.in_(demo_campaigns)))).all())
            if demo_campaigns else []
        )
        counts: dict[str, int] = {}

        async def run(key: str, statement: Any) -> None:
            counts[key] = (await db.execute(statement)).rowcount or 0

        await run("pipeline_runs", delete(PipelineRun).where(PipelineRun.user_id == user_id, PipelineRun.trigger == "demo"))
        await run("agent_runs", delete(AgentRun).where(AgentRun.user_id == user_id, AgentRun.input["demo"].as_string() == "true"))
        await run("signals", delete(Signal).where(Signal.user_id == user_id, Signal.raw_data["demo"].as_string() == "true"))
        message_filter = Message.send_mode == "demo"
        if demo_leads:
            message_filter = or_(message_filter, Message.lead_id.in_(demo_leads))
        await run("messages", delete(Message).where(Message.user_id == user_id, message_filter))
        counts.update(signal_scans=0, lead_profiles=0, leads=0, campaigns=0)
        if demo_leads:
            await run("lead_profiles", delete(LeadProfile).where(LeadProfile.lead_id.in_(demo_leads)))
            await run("leads", delete(Lead).where(Lead.user_id == user_id, Lead.id.in_(demo_leads)))
        if demo_campaigns:
            await run("signal_scans", delete(SignalScan).where(SignalScan.user_id == user_id, SignalScan.campaign_id.in_(demo_campaigns)))
            await run("campaigns", delete(Campaign).where(Campaign.user_id == user_id, Campaign.id.in_(demo_campaigns)))
        await db.commit()
    return counts
