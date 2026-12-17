import os
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from statistics import median
from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from database.connection import get_db
from database.models import AgentRun, Campaign, Lead, LeadProfile, Message, OutreachSequence, Signal
from proscout.orchestrator.graph import create_pipeline_plan

router = APIRouter(prefix="/console", tags=["console"])

AGENT_LABELS = {
    "signal_watcher": ("Signal Watcher", "Detects buying signals"),
    "lead_researcher": ("Lead Researcher", "Enriches company and contact context"),
    "persona_builder": ("Persona Builder", "Builds decision-maker profiles"),
    "channel_router": ("Channel Router", "Chooses the outreach channel"),
    "message_writer": ("Message Writer", "Creates outbound drafts"),
    "outreach_executor": ("Outreach Executor", "Sends messages through connected channels"),
    "followup_scheduler": ("Follow-up Scheduler", "Schedules next touches"),
    "crm_logger": ("CRM Logger", "Logs activity to CRM"),
    "lost_deal_analyzer": ("Lost Deal Analyzer", "Analyzes lost-deal patterns"),
}


def iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def configured(*names: str) -> bool:
    return any(bool(os.getenv(name)) for name in names)


def env_bool(name: str) -> bool | None:
    value = os.getenv(name)
    if value is None:
        return None
    return value.strip().lower() in {"1", "true", "yes", "on"}


def safe_json(value: Any) -> Any:
    return value if value is not None else None


def status_class(status: str | None) -> str:
    normalized = (status or "").lower()
    if normalized in {"sent", "delivered", "opened", "clicked", "replied", "outreach_sent"}:
        return "sent"
    if normalized in {"running", "researching", "ready", "active"}:
        return "running"
    if normalized in {"draft", "new"}:
        return "drafting"
    if normalized in {"failed", "lost", "bounced"}:
        return "lost"
    return "approval"


def signal_label(signal_type: str | None, trigger_reason: str | None) -> str:
    if trigger_reason:
        return trigger_reason
    if signal_type:
        return f"{signal_type.replace('_', ' ').title()} signal recorded."
    return "No buying signal recorded."


def detail_items(lead: Lead | None, campaign: Campaign | None, profile: LeadProfile | None) -> list[dict[str, str]]:
    details: list[dict[str, str]] = []
    if campaign:
        details.append({"label": "Campaign", "value": campaign.name})
    if lead:
        for label, value in (
            ("Industry", lead.industry),
            ("Company size", lead.company_size),
            ("Country", lead.country),
            ("Domain", lead.company_domain),
            ("Contact email", lead.contact_email),
        ):
            if value:
                details.append({"label": label, "value": value})
    if profile and profile.cached_at:
        details.append({"label": "Profile cached", "value": profile.cached_at.isoformat()})
    return details


def evidence_items(signal: Signal | None, lead: Lead | None) -> list[dict[str, str]]:
    evidence: list[dict[str, str]] = []
    if signal:
        evidence.extend(
            [
                {"label": "Signal type", "value": signal.signal_type},
                {"label": "Strength", "value": signal.signal_strength},
                {"label": "Detected", "value": signal.detected_at.isoformat() if signal.detected_at else ""},
            ]
        )
        if signal.company_domain:
            evidence.append({"label": "Source domain", "value": signal.company_domain})
    elif lead:
        if lead.signal_type:
            evidence.append({"label": "Signal type", "value": lead.signal_type})
        if lead.signal_strength:
            evidence.append({"label": "Strength", "value": lead.signal_strength})
    return [item for item in evidence if item["value"]]


def profile_memory(profile: LeadProfile | None) -> list[dict[str, str]]:
    if not profile:
        return []

    memory: list[dict[str, str]] = []
    for label, values in (
        ("Pain signal", profile.pain_signals),
        ("Tech stack", profile.tech_stack),
    ):
        if isinstance(values, list):
            memory.extend({"label": label, "value": str(value)} for value in values if value)
        elif isinstance(values, dict):
            memory.extend({"label": label, "value": f"{key}: {value}"} for key, value in values.items())

    persona = profile.persona_profile
    if isinstance(persona, dict):
        for key in ("name", "role", "communication_style", "preferred_channel"):
            value = persona.get(key)
            if value:
                memory.append({"label": key.replace("_", " ").title(), "value": str(value)})

    return memory


def message_payload(message: Message) -> dict[str, Any]:
    return {
        "id": str(message.id),
        "channel": message.channel,
        "direction": message.direction,
        "subject": message.subject,
        "body": message.body,
        "status": message.status,
        "variant": message.variant,
        "created_at": iso(message.created_at),
        "sent_at": iso(message.sent_at),
        "opened_at": iso(message.opened_at),
        "replied_at": iso(message.replied_at),
    }


def agent_payload(run: AgentRun) -> dict[str, Any]:
    return {
        "id": str(run.id),
        "agent_name": run.agent_name,
        "status": run.status,
        "input": safe_json(run.input),
        "output": safe_json(run.output),
        "error": run.error,
        "tokens_used": run.tokens_used,
        "duration_ms": run.duration_ms,
        "created_at": iso(run.created_at),
    }


def sequence_payload(sequence: OutreachSequence) -> dict[str, Any]:
    return {
        "id": str(sequence.id),
        "current_step": sequence.current_step,
        "status": sequence.status,
        "next_action_at": iso(sequence.next_action_at),
        "created_at": iso(sequence.created_at),
        "updated_at": iso(sequence.updated_at),
    }


def build_outcome_trend(messages: list[Message]) -> list[dict[str, Any]]:
    if not messages:
        return []

    today = datetime.now(UTC).date()
    first_day = today - timedelta(days=11)
    buckets = {
        first_day + timedelta(days=offset): {"sent": 0, "replied": 0}
        for offset in range(12)
    }
    sent_statuses = {"sent", "delivered", "opened", "clicked", "replied"}

    for message in messages:
        event_at = message.sent_at or message.created_at
        if not event_at:
            continue
        event_day = event_at.astimezone(UTC).date()
        if event_day not in buckets:
            continue
        if message.status in sent_statuses or message.sent_at:
            buckets[event_day]["sent"] += 1
        if message.status == "replied" or message.replied_at:
            buckets[event_day]["replied"] += 1

    return [
        {
            "date": day.isoformat(),
            "sent": counts["sent"],
            "replied": counts["replied"],
            "reply_rate": (counts["replied"] / counts["sent"]) if counts["sent"] else 0,
        }
        for day, counts in buckets.items()
        if counts["sent"] or counts["replied"]
    ]


@router.get("/state")
async def console_state(db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    campaigns = (await db.execute(select(Campaign).order_by(Campaign.created_at.desc()))).scalars().all()
    leads = (await db.execute(select(Lead).order_by(Lead.created_at.desc()))).scalars().all()
    profiles = (await db.execute(select(LeadProfile))).scalars().all()
    messages = (await db.execute(select(Message).order_by(Message.created_at.desc()))).scalars().all()
    sequences = (
        await db.execute(select(OutreachSequence).order_by(OutreachSequence.created_at.desc()))
    ).scalars().all()
    agent_runs = (await db.execute(select(AgentRun).order_by(AgentRun.created_at.desc()))).scalars().all()
    signals = (await db.execute(select(Signal).order_by(Signal.detected_at.desc()))).scalars().all()

    campaigns_by_id = {str(campaign.id): campaign for campaign in campaigns}
    profiles_by_lead = {str(profile.lead_id): profile for profile in profiles}

    messages_by_lead: dict[str, list[Message]] = defaultdict(list)
    for message in messages:
        messages_by_lead[str(message.lead_id)].append(message)

    sequences_by_lead: dict[str, list[OutreachSequence]] = defaultdict(list)
    for sequence in sequences:
        sequences_by_lead[str(sequence.lead_id)].append(sequence)

    agent_runs_by_lead: dict[str, list[AgentRun]] = defaultdict(list)
    agent_runs_without_lead: list[AgentRun] = []
    for run in agent_runs:
        if run.lead_id:
            agent_runs_by_lead[str(run.lead_id)].append(run)
        else:
            agent_runs_without_lead.append(run)

    signals_by_lead: dict[str, list[Signal]] = defaultdict(list)
    unlinked_signals: list[Signal] = []
    for signal in signals:
        if signal.lead_id:
            signals_by_lead[str(signal.lead_id)].append(signal)
        else:
            unlinked_signals.append(signal)

    accounts: list[dict[str, Any]] = []
    for lead in leads:
        lead_id = str(lead.id)
        lead_signals = signals_by_lead.get(lead_id, [])
        latest_signal = lead_signals[0] if lead_signals else None
        campaign = campaigns_by_id.get(str(lead.campaign_id)) if lead.campaign_id else None
        profile = profiles_by_lead.get(lead_id)
        lead_messages = messages_by_lead.get(lead_id, [])
        latest_message = lead_messages[0] if lead_messages else None
        lead_runs = agent_runs_by_lead.get(lead_id, [])
        strength = (latest_signal.signal_strength if latest_signal else lead.signal_strength) or "none"
        status = latest_message.status if latest_message else lead.status

        accounts.append(
            {
                "id": lead_id,
                "kind": "lead",
                "lead_id": lead_id,
                "campaign_id": str(lead.campaign_id) if lead.campaign_id else None,
                "company": lead.company_name,
                "domain": lead.company_domain,
                "person": lead.contact_name,
                "role": lead.contact_title,
                "email": lead.contact_email,
                "industry": lead.industry,
                "country": lead.country,
                "strength": strength,
                "source": latest_signal.signal_type if latest_signal else lead.signal_type,
                "channel": latest_message.channel if latest_message else None,
                "status": status,
                "status_class": status_class(status),
                "trace": str(lead_runs[0].id) if lead_runs else None,
                "signal": signal_label(
                    latest_signal.signal_type if latest_signal else lead.signal_type,
                    latest_signal.trigger_reason if latest_signal else lead.notes,
                ),
                "details": detail_items(lead, campaign, profile),
                "evidence": evidence_items(latest_signal, lead),
                "messages": [message_payload(message) for message in lead_messages],
                "sequences": [sequence_payload(sequence) for sequence in sequences_by_lead.get(lead_id, [])],
                "agent_runs": [agent_payload(run) for run in lead_runs],
                "memory": profile_memory(profile),
                "created_at": iso(lead.created_at),
                "updated_at": iso(lead.updated_at),
            }
        )

    lead_ids_with_signals = {str(signal.lead_id) for signal in signals if signal.lead_id}
    for signal in unlinked_signals:
        if str(signal.lead_id) in lead_ids_with_signals:
            continue
        accounts.append(
            {
                "id": str(signal.id),
                "kind": "signal",
                "lead_id": None,
                "campaign_id": None,
                "company": signal.company_name,
                "domain": signal.company_domain,
                "person": None,
                "role": None,
                "email": None,
                "industry": None,
                "country": None,
                "strength": signal.signal_strength,
                "source": signal.signal_type,
                "channel": None,
                "status": "processed" if signal.processed else "new",
                "status_class": status_class("ready" if signal.processed else "new"),
                "trace": None,
                "signal": signal_label(signal.signal_type, signal.trigger_reason),
                "details": [],
                "evidence": evidence_items(signal, None),
                "messages": [],
                "sequences": [],
                "agent_runs": [],
                "memory": [],
                "created_at": iso(signal.detected_at),
                "updated_at": None,
            }
        )

    accounts.sort(key=lambda item: item.get("created_at") or "", reverse=True)

    message_writer_durations = [
        run.duration_ms
        for run in agent_runs
        if run.agent_name == "message_writer" and run.duration_ms is not None
    ]
    sent_messages = [
        message
        for message in messages
        if message.status in {"sent", "delivered", "opened", "clicked", "replied"} or message.sent_at
    ]
    replied_messages = [
        message for message in messages if message.status == "replied" or message.replied_at is not None
    ]

    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "accounts": accounts,
        "metrics": {
            "high_intent": sum(
                1
                for signal in signals
                if signal.signal_strength == "high"
            )
            + sum(1 for lead in leads if lead.signal_strength == "high" and str(lead.id) not in signals_by_lead),
            "signal_to_draft_ms": median(message_writer_durations) if message_writer_durations else None,
            "approval_queue": sum(1 for message in messages if message.status == "draft"),
            "reply_rate": (len(replied_messages) / len(sent_messages)) if sent_messages else None,
            "total_leads": len(leads),
            "total_signals": len(signals),
            "total_messages": len(messages),
            "total_campaigns": len(campaigns),
        },
        "agents": [
            {
                "name": agent_name,
                "label": AGENT_LABELS.get(agent_name, (agent_name.replace("_", " ").title(), ""))[0],
                "description": AGENT_LABELS.get(agent_name, ("", ""))[1],
            }
            for agent_name in create_pipeline_plan()
        ],
        "recent_agent_runs": [agent_payload(run) for run in agent_runs_without_lead[:20]],
        "integrations": [
            {"name": "HubSpot", "description": "CRM sync", "connected": configured("HUBSPOT_ACCESS_TOKEN")},
            {"name": "Gmail", "description": "Email sender", "connected": configured("GMAIL_CREDENTIALS_PATH")},
            {
                "name": "Twilio WhatsApp",
                "description": "WhatsApp channel",
                "connected": configured("TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_WHATSAPP_NUMBER"),
            },
            {"name": "Apollo", "description": "Lead enrichment", "connected": configured("APOLLO_API_KEY")},
            {"name": "Clearbit", "description": "Company enrichment", "connected": configured("CLEARBIT_API_KEY")},
            {
                "name": "Notion",
                "description": "Playbooks and loss reports",
                "connected": configured("NOTION_API_KEY"),
            },
            {
                "name": "Slack",
                "description": "Pipeline alerts",
                "connected": configured("SLACK_BOT_TOKEN", "SLACK_PIPELINE_CHANNEL_ID"),
            },
            {"name": "Redis", "description": "Queue backend", "connected": configured("REDIS_URL")},
            {"name": "Pinecone", "description": "Conversation memory (cloud)", "connected": configured("PINECONE_API_KEY")},
            {"name": "Qdrant", "description": "Conversation memory (local)", "connected": configured("QDRANT_URL", "QDRANT_PATH")},
        ],
        "runtime_controls": [
            {
                "name": "Approval gate",
                "description": "Require review before cold outreach sends.",
                "value": env_bool("APPROVAL_GATE_ENABLED"),
                "env": "APPROVAL_GATE_ENABLED",
            },
            {
                "name": "Auto-send warm replies",
                "description": "Allow replies and booked meetings to bypass review.",
                "value": env_bool("AUTO_SEND_WARM_REPLIES"),
                "env": "AUTO_SEND_WARM_REPLIES",
            },
            {
                "name": "Slack escalation",
                "description": "Notify the team when a lead clicks or books.",
                "value": env_bool("SLACK_ESCALATION_ENABLED"),
                "env": "SLACK_ESCALATION_ENABLED",
            },
        ],
        "outcome_trend": build_outcome_trend(messages),
        "capabilities": {
            "pipeline_actions": False,
            "message_sending": configured("GMAIL_CREDENTIALS_PATH", "TWILIO_ACCOUNT_SID"),
            "sequence_editing": False,
        },
    }
