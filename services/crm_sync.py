"""CRM Logger: one-way push of leads, outreach and outcomes to the user's HubSpot.

Hooks call sync_bg(event, user_id, lead_id, ...) and return immediately; the
sync runs in a background task with its own database session. sync_lead()
never raises: failures are stored in crm_links.last_error and as a failed
AgentRun.

Rules:
- Push only. Nothing is read from HubSpot except to find existing records and
  to see which of their properties are blank.
- Fill blanks only: a value that already exists in HubSpot is never
  overwritten. The one deliberate exception is the deal stage, which Proscout
  moves when the user records an outcome.
- The access token is a secret: never returned by an API, never logged.

Config (user_integrations, provider "hubspot"):
  {access_token, hub_id, ui_domain, scopes, pipeline_id, pipeline_label,
   stage_new, stage_booked, stage_lost, stage_labels, create_deals, log_notes}
"""

from __future__ import annotations

import asyncio
import html
import logging
import os
import re
from datetime import UTC, datetime
from time import perf_counter
from typing import Any
from uuid import UUID

from sqlalchemy import select

from database.connection import AsyncSessionLocal
from database.models import AgentRun, CrmLink, Lead, LeadProfile, Message, UserIntegration
from integrations.hubspot_client import HubSpotClient, HubSpotError

from services.oauth import hubspot_access_token
logger = logging.getLogger(__name__)

PROVIDER = "hubspot"
AGENT_NAME = "crm_logger"
EVENTS = ("email_sent", "outcome", "unsubscribed", "manual")
DEAL_EVENTS = ("email_sent", "outcome")
NOTE_EVENTS = ("email_sent", "outcome", "unsubscribed")

REQUIRED_SCOPES = [
    "crm.objects.contacts.read",
    "crm.objects.contacts.write",
    "crm.objects.companies.read",
    "crm.objects.companies.write",
    "crm.objects.deals.read",
    "crm.objects.deals.write",
    "crm.schemas.contacts.read",
    "crm.schemas.companies.read",
    "crm.schemas.deals.read",
]

OUTCOME_LABELS = {"replied": "Replied", "meeting_booked": "Meeting booked", "lost": "Not interested"}
DESCRIPTION_MAX = 500
TEST_MODE_PREFIX = "[TEST MODE: delivered to the user's test inbox, not to this contact]"

# Strong references so background tasks are not garbage collected mid-flight.
_tasks: set[asyncio.Task] = set()
# One sync at a time per lead, and one find-or-create at a time per company.
_lead_locks: dict[str, asyncio.Lock] = {}
_company_locks: dict[str, asyncio.Lock] = {}


def _release_lock(locks: dict[str, asyncio.Lock], key: str, lock: asyncio.Lock) -> None:
    """Forget a lock nobody holds or waits for, so the dicts do not grow forever."""
    if not lock.locked() and not getattr(lock, "_waiters", None) and locks.get(key) is lock:
        locks.pop(key, None)


# ----------------------------------------------------------------- settings


def _uuid(value: Any) -> UUID | None:
    try:
        return UUID(str(value)) if value else None
    except (TypeError, ValueError):
        return None


async def get_hubspot_integration(db, user_id: Any) -> UserIntegration | None:
    return await db.scalar(
        select(UserIntegration).where(
            UserIntegration.user_id == _uuid(user_id), UserIntegration.provider == PROVIDER
        )
    )


def is_connected(row: UserIntegration | None) -> bool:
    return bool(row is not None and row.enabled and (row.config or {}).get("access_token"))


def mask_token(token: str | None) -> str | None:
    if not token:
        return None
    return f"pat-...{token[-4:]}"


def missing_scopes(scopes: list[str] | None) -> list[str]:
    if scopes is None:  # token type that cannot report its scopes
        return []
    have = set(scopes)
    return [scope for scope in REQUIRED_SCOPES if scope not in have]


_DOMAIN_RE = re.compile(r"^[a-z0-9-]+(\.[a-z0-9-]+)*\.hubspot\.com$")


def ui_domain(account_domain: str | None = None) -> str:
    """The account's own UI domain (EU accounts differ), else HUBSPOT_UI_DOMAIN."""
    for candidate in (account_domain, os.getenv("HUBSPOT_UI_DOMAIN"), "app.hubspot.com"):
        domain = re.sub(r"^https?://", "", (candidate or "").strip().lower()).strip("/")
        if domain and _DOMAIN_RE.match(domain):
            return domain
    return "app.hubspot.com"


def record_url(
    hub_id: str | None, object_type_id: str, object_id: str | None, account_domain: str | None = None
) -> str | None:
    if not hub_id or not object_id:
        return None
    return f"https://{ui_domain(account_domain)}/contacts/{hub_id}/record/{object_type_id}/{object_id}"


# ----------------------------------------------------------------- pipeline


def _is_closed(stage: dict) -> bool:
    value = (stage.get("metadata") or {}).get("isClosed")
    return value is True or str(value).strip().lower() == "true"


def _probability(stage: dict) -> float | None:
    try:
        return float((stage.get("metadata") or {}).get("probability"))
    except (TypeError, ValueError):
        return None


def _order(item: dict) -> float:
    try:
        return float(item.get("displayOrder") or 0)
    except (TypeError, ValueError):
        return 0.0


async def discover_pipeline(client: HubSpotClient) -> dict[str, Any]:
    """Pick the deal pipeline and the stages Proscout moves deals into."""
    pipelines = await client.get_deal_pipelines()
    empty = {
        "pipeline_id": None, "pipeline_label": None,
        "stage_new": None, "stage_booked": None, "stage_lost": None, "stage_labels": {},
    }
    if not pipelines:
        return empty
    pipeline = next((p for p in pipelines if str(p.get("id")) == "default"), None)
    if pipeline is None:
        pipeline = sorted(pipelines, key=_order)[0]

    stages = list(pipeline.get("stages") or [])
    open_stages = sorted((s for s in stages if not _is_closed(s)), key=_order)
    lost = next(
        (s for s in sorted(stages, key=_order) if _is_closed(s) and _probability(s) == 0.0),
        None,
    )
    stage_new = open_stages[0]["id"] if open_stages else None
    stage_booked = open_stages[1]["id"] if len(open_stages) > 1 else stage_new
    return {
        "pipeline_id": str(pipeline.get("id")),
        "pipeline_label": pipeline.get("label"),
        "stage_new": stage_new,
        "stage_booked": stage_booked,
        "stage_lost": lost["id"] if lost else None,
        "stage_labels": {str(s.get("id")): s.get("label") for s in stages},
    }


# ----------------------------------------------------------------- sync


def _clean_domain(value: str | None) -> str | None:
    if not value:
        return None
    domain = re.sub(r"^[a-z]+://", "", value.strip().lower())
    domain = domain.split("/")[0].split("?")[0]
    domain = re.sub(r"^www\.", "", domain)
    return domain or None


def _blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _fill_blanks(existing: dict | None, ours: dict) -> dict:
    """Only the properties HubSpot has empty and we can fill."""
    props = (existing or {}).get("properties") or {}
    return {k: v for k, v in ours.items() if not _blank(v) and _blank(props.get(k))}


def _non_empty(props: dict) -> dict:
    return {k: v for k, v in props.items() if not _blank(v)}


def _split_name(full: str | None) -> tuple[str | None, str | None]:
    if not full or not full.strip():
        return None, None
    parts = full.strip().split(" ", 1)
    return parts[0], (parts[1].strip() if len(parts) > 1 else None)


def _html_text(text: str | None) -> str:
    return html.escape(text or "", quote=False).replace("\r\n", "\n").replace("\n", "<br>")


def _step_label(step: int | None) -> str:
    step = int(step or 0)
    return "Initial" if step == 0 else f"Follow-up {step}"


def build_note(event: str, message: Message | None = None, outcome: str | None = None) -> str | None:
    if event == "email_sent" and message is not None:
        parts = []
        if (message.send_mode or "") == "test":
            parts.append(f"<p><strong>{html.escape(TEST_MODE_PREFIX, quote=False)}</strong></p>")
        parts.append(f"<p><strong>Proscout: email sent</strong> ({_step_label(message.step)})</p>")
        if message.subject:
            parts.append(f"<p><strong>Subject:</strong> {html.escape(message.subject, quote=False)}</p>")
        parts.append(f"<p>{_html_text(message.body)}</p>")
        return "".join(parts)
    if event == "outcome" and outcome in OUTCOME_LABELS:
        return f"<p><strong>Proscout: marked {OUTCOME_LABELS[outcome]}</strong></p>"
    if event == "unsubscribed":
        return "<p><strong>Proscout: contact unsubscribed; follow-up sequence stopped</strong></p>"
    return None


async def _known_company_id(db, user_id: UUID, lead: Lead, hub_id: str, domain: str | None) -> str | None:
    """A company another lead of this user already created in the same hub.

    HubSpot search is eventually consistent, so a company created a moment ago
    may not be searchable yet; this avoids creating it twice.
    """
    match = Lead.company_domain == lead.company_domain if domain else Lead.company_name == lead.company_name
    return await db.scalar(
        select(CrmLink.company_id)
        .join(Lead, Lead.id == CrmLink.lead_id)
        .where(
            CrmLink.user_id == user_id,
            CrmLink.provider == PROVIDER,
            CrmLink.hub_id == hub_id,
            CrmLink.company_id.is_not(None),
            match,
        )
        .limit(1)
    )


async def _sync_company(client, db, user_id, lead, profile, hub_id, company_id, actions) -> str | None:
    domain = _clean_domain(lead.company_domain)
    name = (profile.get("company_name") or lead.company_name or "").strip() or None
    if not domain and not name:
        return company_id
    description = profile.get("description")
    ours = {
        "name": name,
        "domain": domain,
        "city": profile.get("city"),
        "country": profile.get("country") or lead.country,
        "description": description[:DESCRIPTION_MAX] if isinstance(description, str) else None,
    }

    lock_key = f"{hub_id}:{domain or (name or '').lower()}"
    lock = _company_locks.setdefault(lock_key, asyncio.Lock())
    try:
        async with lock:
            existing = await client.get_company(company_id) if company_id else None
            if existing is None:
                known = await _known_company_id(db, user_id, lead, hub_id, domain)
                existing = await client.get_company(known) if known else None
            if existing is None:
                existing = await client.find_company(domain=domain, name=None if domain else name)
            if existing is None:
                created = await client.create_company(_non_empty(ours))
                actions.append("company_created")
                return str(created["id"])
    finally:
        _release_lock(_company_locks, lock_key, lock)

    company_id = str(existing["id"])
    blanks = _fill_blanks(existing, ours)
    if blanks:
        await client.update_company(company_id, blanks)
        actions.append(f"company_filled:{','.join(sorted(blanks))}")
    else:
        actions.append("company_found")
    return company_id


async def _sync_contact(client, lead, company_name, contact_id, actions) -> str | None:
    email = (lead.contact_email or "").strip()
    if not email:
        return contact_id
    first, last = _split_name(lead.contact_name)
    ours = {
        "email": email,  # always the lead's real address, even in test mode
        "firstname": first,
        "lastname": last,
        "jobtitle": lead.contact_title,
        "company": company_name,
    }
    existing = await client.get_contact(contact_id) if contact_id else None
    if existing is not None:
        existing_email = ((existing.get("properties") or {}).get("email") or "").lower()
        if existing_email and existing_email != email.lower():
            existing = None  # the lead's email changed: find the right contact
    if existing is None:
        existing = await client.find_contact(email)
    if existing is None:
        try:
            created = await client.create_contact(_non_empty(ours))
            actions.append("contact_created")
            return str(created["id"])
        except HubSpotError as exc:
            # Created moments ago but not searchable yet.
            if exc.status == 409 and exc.existing_id:
                existing = await client.get_contact(exc.existing_id)
            if existing is None:
                raise

    contact_id = str(existing["id"])
    blanks = _fill_blanks(existing, ours)
    if blanks:
        await client.update_contact(contact_id, blanks)
        actions.append(f"contact_filled:{','.join(sorted(blanks))}")
    else:
        actions.append("contact_found")
    return contact_id


async def _sync_deal(client, config, event, outcome, company_name, ids, actions) -> None:
    if event not in DEAL_EVENTS or not config.get("create_deals", True):
        return
    pipeline_id, stage_new = config.get("pipeline_id"), config.get("stage_new")

    async def create() -> None:
        if not pipeline_id or not stage_new:
            logger.info("[HubSpot] deal skipped: no deal pipeline was found when connecting")
            actions.append("deal_skipped:no_pipeline")
            return
        deal = await client.create_deal(
            {"dealname": f"{company_name or 'Lead'} - Proscout outreach", "pipeline": pipeline_id, "dealstage": stage_new},
            ids["contact_id"],
            ids["company_id"],
        )
        ids["deal_id"] = str(deal["id"])
        actions.append("deal_created")

    async def move(stage_key: str) -> None:
        stage = config.get(stage_key)
        if not stage:
            logger.info("[HubSpot] deal move skipped: no %s stage in the pipeline", stage_key.removeprefix("stage_"))
            actions.append(f"deal_move_skipped:{stage_key}")
            return
        if not ids["deal_id"]:
            return
        await client.update_deal(ids["deal_id"], {"dealstage": stage})
        actions.append(f"deal_moved:{stage_key.removeprefix('stage_')}")

    if event == "email_sent" and not ids["deal_id"]:
        await create()
    elif event == "outcome" and outcome == "meeting_booked":
        if not ids["deal_id"]:
            await create()
        await move("stage_booked")
    elif event == "outcome" and outcome == "lost":
        if ids["deal_id"]:
            await move("stage_lost")
        else:
            actions.append("deal_move_skipped:no_deal")


async def _save_link(user_id, lead_id, hub_id, ids, error: str | None) -> None:
    async with AsyncSessionLocal() as db:
        link = await db.scalar(
            select(CrmLink).where(CrmLink.lead_id == lead_id, CrmLink.provider == PROVIDER)
        )
        if link is None:
            if await db.scalar(select(Lead.id).where(Lead.id == lead_id)) is None:
                return  # lead deleted meanwhile
            link = CrmLink(user_id=user_id, lead_id=lead_id, provider=PROVIDER)
            db.add(link)
        link.hub_id = hub_id
        link.company_id = ids.get("company_id")
        link.contact_id = ids.get("contact_id")
        link.deal_id = ids.get("deal_id")
        if error is None:
            link.synced_at = datetime.now(UTC)
        link.last_error = error
        await db.commit()


async def _log_run(user_id, lead_id, run_input, status, output=None, error=None, started=None) -> None:
    async with AsyncSessionLocal() as db:
        lead_exists = await db.scalar(select(Lead.id).where(Lead.id == lead_id))
        db.add(AgentRun(
            user_id=user_id,
            lead_id=lead_id if lead_exists else None,
            agent_name=AGENT_NAME,
            status=status,
            input=run_input,
            output=output,
            error=error,
            duration_ms=int((perf_counter() - started) * 1000) if started else None,
        ))
        await db.commit()


async def _sync_locked(user_id: UUID, lead_id: UUID, event: str, config: dict, message_id, outcome) -> str | None:
    started = perf_counter()
    run_input = {"event": event, "lead_id": str(lead_id)}
    if outcome:
        run_input["outcome"] = outcome
    hub_id = str(config.get("hub_id") or "")
    ids: dict[str, str | None] = {"company_id": None, "contact_id": None, "deal_id": None}
    actions: list[str] = []

    try:
        async with AsyncSessionLocal() as db:
            lead = await db.scalar(select(Lead).where(Lead.id == lead_id, Lead.user_id == user_id))
            if lead is None:
                logger.info("[HubSpot] skipped: lead %s not found", lead_id)
                return None
            profile_row = await db.scalar(select(LeadProfile).where(LeadProfile.lead_id == lead_id))
            profile = (profile_row.raw_enrichment if profile_row else None) or {}
            if not isinstance(profile, dict):
                profile = {}
            link = await db.scalar(
                select(CrmLink).where(CrmLink.lead_id == lead_id, CrmLink.provider == PROVIDER)
            )
            if link is not None and (link.hub_id or "") == hub_id:
                ids = {"company_id": link.company_id, "contact_id": link.contact_id, "deal_id": link.deal_id}
            message = None
            if event == "email_sent" and _uuid(message_id):
                message = await db.scalar(
                    select(Message).where(Message.id == _uuid(message_id), Message.lead_id == lead_id)
                )
            company_name = (profile.get("company_name") or lead.company_name or "").strip() or None

            token = await hubspot_access_token(user_id) or config["access_token"]  # refreshes one-click tokens
            async with HubSpotClient(token) as client:
                # 1. company
                ids["company_id"] = await _sync_company(
                    client, db, user_id, lead, profile, hub_id, ids["company_id"], actions
                )
                # 2. contact
                ids["contact_id"] = await _sync_contact(client, lead, company_name, ids["contact_id"], actions)
                if ids["contact_id"] and ids["company_id"]:
                    await client.associate_contact_company(ids["contact_id"], ids["company_id"])
                # 3. deal
                await _sync_deal(client, config, event, outcome, company_name, ids, actions)
                # 4. note
                if event in NOTE_EVENTS and config.get("log_notes", True):
                    body = build_note(event, message, outcome)
                    if body and any(ids.values()):
                        when = (message.sent_at if message is not None and message.sent_at else datetime.now(UTC))
                        await client.create_note(
                            body, when.isoformat(), ids["contact_id"], ids["company_id"], ids["deal_id"]
                        )
                        actions.append("note_logged")

        # 5. record the result
        await _save_link(user_id, lead_id, hub_id, ids, None)
        await _log_run(
            user_id, lead_id, run_input, "completed",
            output={**ids, "actions": actions}, started=started,
        )
        logger.info(
            "[HubSpot] company=%s contact=%s deal=%s", ids["company_id"], ids["contact_id"], ids["deal_id"]
        )
        return None
    except Exception as exc:
        if isinstance(exc, HubSpotError):
            status, text = exc.status, exc.message
            error = f"HubSpot {exc.status}: {exc.message}" if exc.status else f"HubSpot {exc.message}"
        else:
            status, text = "error", type(exc).__name__
            error = f"Sync failed ({type(exc).__name__})"
        logger.info("[HubSpot] failed: %s %s", status, text)
        try:
            await _save_link(user_id, lead_id, hub_id, ids, error)
            await _log_run(
                user_id, lead_id, run_input, "failed",
                output={**ids, "actions": actions}, error=error, started=started,
            )
        except Exception as save_exc:
            logger.info("[HubSpot] failed: could not record the error (%s)", type(save_exc).__name__)
        return error


async def sync_lead(
    user_id: Any,
    lead_id: Any,
    event: str,
    message_id: Any = None,
    outcome: str | None = None,
) -> str | None:
    """Push one lead to HubSpot. Returns None on success or skip, else the error text. Never raises."""
    try:
        lead_uuid = _uuid(lead_id)
        if lead_uuid is None or event not in EVENTS:
            logger.info("[HubSpot] skipped: bad lead or event (%s)", event)
            return None
        async with AsyncSessionLocal() as db:
            user_uuid = _uuid(user_id)
            if user_uuid is None:  # some hooks (stop_sequence) only know the lead
                user_uuid = await db.scalar(select(Lead.user_id).where(Lead.id == lead_uuid))
            if user_uuid is None:
                return None
            row = await get_hubspot_integration(db, user_uuid)
            if not is_connected(row):
                return None
            config = dict(row.config or {})

        logger.info("[HubSpot] sync event=%s lead=%s", event, lead_uuid)
        key = str(lead_uuid)
        lock = _lead_locks.setdefault(key, asyncio.Lock())
        try:
            async with lock:
                return await _sync_locked(user_uuid, lead_uuid, event, config, message_id, outcome)
        finally:
            _release_lock(_lead_locks, key, lock)
    except Exception as exc:
        logger.info("[HubSpot] failed: error %s", type(exc).__name__)
        return f"Sync failed ({type(exc).__name__})"


def sync_bg(event: str, user_id: Any, lead_id: Any, message_id: Any = None, outcome: str | None = None) -> None:
    """Fire-and-forget: schedule sync_lead() and return immediately. Never raises."""
    try:
        task = asyncio.get_running_loop().create_task(
            sync_lead(user_id, lead_id, event, message_id=message_id, outcome=outcome)
        )
        _tasks.add(task)
        task.add_done_callback(_tasks.discard)
    except Exception as exc:
        logger.info("[HubSpot] failed: could not schedule %s (%s)", event, type(exc).__name__)
