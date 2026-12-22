"""Maps Proscout onto A2A 1.0 and holds the read-only serializers shared by the
Public API and the A2A server (Feature 23).

Task model: a task is the ROOT pipeline run started through A2A. Resumes are new
runs linked by parent_run_id; the "latest run" is the newest run in that chain.
agent_messages of every run in the chain become the task history.

Nothing here sends, approves or deletes, and no serializer returns an email
address, phone number or LinkedIn URL.
"""

from __future__ import annotations

import base64
import binascii
import json
import re
import uuid
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import and_, exists, func, or_, select

from api.leads import backfill_company_name, normalized_domain
from database.models import AgentMessage, Campaign, Lead, LeadProfile, Message, PipelineRun
from services.api_keys import ApiError, ApiRunLink
from services.webhooks import iso_utc, scrub

PROTOCOL_VERSION = "1.0"
SUPPORTED_VERSIONS = ["1.0"]
SKILL_ID = "prepare-outreach-drafts"
DRAFT_STATUSES = ("draft", "approved")
HISTORY_MAX = 50
CHAIN_MAX = 50
NOTES_MAX = 5000
NAME_MAX = 255

# JSON-RPC 2.0 + A2A 1.0 error codes (a2a-protocol.org, section 9.5 / error table)
PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603
TASK_NOT_FOUND = -32001
TASK_NOT_CANCELABLE = -32002
PUSH_NOT_SUPPORTED = -32003
UNSUPPORTED_OPERATION = -32004
VERSION_NOT_SUPPORTED = -32009
SERVER_ERROR = -32000  # implementation-defined server error (JSON-RPC reserves -32000..-32099)

SUPPORTED_METHODS = ("SendMessage", "GetTask", "CancelTask")
UNSUPPORTED_METHODS = (
    "SendStreamingMessage",
    "SubscribeToTask",
    "ListTasks",
    "CreateTaskPushNotificationConfig",
    "GetTaskPushNotificationConfig",
    "ListTaskPushNotificationConfigs",
    "DeleteTaskPushNotificationConfig",
    "GetExtendedAgentCard",
)

STATE_MAP = {
    "queued": "TASK_STATE_SUBMITTED",
    "running": "TASK_STATE_WORKING",
    "input-required": "TASK_STATE_INPUT_REQUIRED",
    "completed": "TASK_STATE_COMPLETED",
    "failed": "TASK_STATE_FAILED",
    "canceled": "TASK_STATE_CANCELED",
}
TERMINAL_STATES = ("TASK_STATE_COMPLETED", "TASK_STATE_FAILED", "TASK_STATE_CANCELED", "TASK_STATE_REJECTED")

DOMAIN_RE = re.compile(r"^(?=.{4,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
TOKEN_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9.\-/:@_%?=&#~+]*")
NOT_DOMAINS = re.compile(r"\.(?:txt|csv|json|pdf|png|jpe?g|gif|docx?|xlsx?|md|py|js|html?)$")


class RpcError(Exception):
    def __init__(self, code: int, message: str, data: Any = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data

    def body(self) -> dict[str, Any]:
        error: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.data is not None:
            error["data"] = self.data
        return error


def map_state(status: str | None) -> str:
    return STATE_MAP.get(status or "", "TASK_STATE_UNSPECIFIED")


# ---------------------------------------------------------------- domains


def clean_domain(value: Any) -> str | None:
    """Normalize like the app does (lowercase, no scheme or www or path) and require a real-looking domain."""
    if not isinstance(value, str):
        return None
    domain = normalized_domain(value)
    if not domain:
        return None
    domain = domain.split(":")[0].split("?")[0].split("#")[0].strip(".")
    return domain if DOMAIN_RE.match(domain) and not NOT_DOMAINS.search(domain) else None


def find_domain(text: str | None) -> str | None:
    """First domain-like token in free text ("Prepare drafts for stripe.com." -> stripe.com).
    Email addresses are skipped."""
    for token in TOKEN_RE.findall(text or ""):
        token = token.rstrip(".,;:!?)'\"")
        if "@" in token:
            continue
        domain = clean_domain(token)
        if domain:
            return domain
    return None


# ---------------------------------------------------------------- leads (shared with the Public API)


def parse_uuid(value: Any) -> UUID | None:
    try:
        return UUID(str(value))
    except (TypeError, ValueError, AttributeError):
        return None


async def owned_campaign(db: Any, user_id: UUID, campaign_id: UUID | None) -> Campaign | None:
    if campaign_id is None:
        return None
    campaign = await db.scalar(select(Campaign).where(Campaign.id == campaign_id, Campaign.user_id == user_id))
    if campaign is None:
        raise ApiError(404, "not_found", "Campaign not found")
    return campaign


async def create_or_find_lead(
    db: Any,
    user_id: UUID,
    *,
    company_domain: str | None = None,
    company_name: str | None = None,
    campaign_id: UUID | None = None,
    notes: str | None = None,
) -> tuple[Lead, bool]:
    """Same rules as POST /api/v1/leads (normalized domain, dedupe per user by
    domain, name backfilled from the domain), but a duplicate returns the existing
    lead instead of a 409. Returns (lead, created)."""
    name = (company_name or "").strip() or None
    raw_domain = (company_domain or "").strip() or None
    if not raw_domain and not name:
        raise ApiError(422, "invalid_request", "Send company_domain or company_name")
    domain = None
    if raw_domain:
        domain = clean_domain(raw_domain)
        if domain is None:
            raise ApiError(422, "invalid_domain", "company_domain is not a valid domain (for example stripe.com)")
    if name and len(name) > NAME_MAX:
        raise ApiError(422, "invalid_request", f"company_name must be {NAME_MAX} characters or fewer")
    notes = (notes or "").strip() or None
    if notes and len(notes) > NOTES_MAX:
        raise ApiError(422, "invalid_request", f"notes must be {NOTES_MAX} characters or fewer")
    await owned_campaign(db, user_id, campaign_id)
    if domain:
        existing = await db.scalar(
            select(Lead).where(Lead.user_id == user_id, func.lower(Lead.company_domain) == domain).limit(1)
        )
        if existing is not None:
            return existing, False
    values: dict[str, Any] = {"company_name": name, "company_domain": domain, "campaign_id": campaign_id, "notes": notes}
    backfill_company_name(values)
    lead = Lead(user_id=user_id, status="new", **values)
    db.add(lead)
    await db.commit()
    await db.refresh(lead)
    return lead, True


def has_drafts_clause():
    return exists().where(
        Message.lead_id == Lead.id,
        Message.channel == "email",
        Message.step == 0,
        Message.status.in_(DRAFT_STATUSES),
    )


def lead_public(lead: Lead, has_drafts: bool) -> dict[str, Any]:
    """Public lead shape. Never email, phone or LinkedIn."""
    return {
        "id": str(lead.id),
        "company_name": lead.company_name,
        "company_domain": lead.company_domain,
        "status": lead.status,
        "campaign_id": str(lead.campaign_id) if lead.campaign_id else None,
        "industry": lead.industry,
        "company_size": lead.company_size,
        "contact_name": lead.contact_name,
        "contact_title": lead.contact_title,
        "has_drafts": bool(has_drafts),
        "created_at": lead.created_at.isoformat() if lead.created_at else None,
    }


async def lead_has_drafts(db: Any, lead_id: UUID) -> bool:
    return bool(
        await db.scalar(
            select(func.count(Message.id)).where(
                Message.lead_id == lead_id,
                Message.channel == "email",
                Message.step == 0,
                Message.status.in_(DRAFT_STATUSES),
            )
        )
    )


def encode_cursor(created_at: datetime, lead_id: UUID) -> str:
    raw = json.dumps({"t": created_at.isoformat(), "id": str(lead_id)}, separators=(",", ":"))
    return base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")


def decode_cursor(cursor: str) -> tuple[datetime, UUID]:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        raw = json.loads(base64.urlsafe_b64decode(padded.encode()).decode())
        created_at = datetime.fromisoformat(raw["t"])
        lead_id = UUID(raw["id"])
    except (ValueError, KeyError, TypeError, binascii.Error, json.JSONDecodeError, UnicodeDecodeError):
        raise ApiError(400, "invalid_cursor", "cursor is not valid; use next_cursor from the previous page") from None
    return created_at, lead_id


def after_cursor(created_at: datetime, lead_id: UUID):
    """Newest first: rows strictly after (created_at, id) in descending order."""
    return or_(Lead.created_at < created_at, and_(Lead.created_at == created_at, Lead.id < lead_id))


def scrub_text(value: str | None, limit: int = 20000) -> str | None:
    """Drafts never carry an address or phone number out of the API."""
    return scrub(value, limit) if value else value


def recommended_variant(drafts: list[Message]) -> str | None:
    """No stored recommendation exists, so: the first variant (A, B, C) whose claim
    check passed; otherwise the first variant."""
    ordered = sorted(drafts, key=lambda m: m.variant or "Z")
    for message in ordered:
        if (message.meta or {}).get("quality_passed") is not False:
            return message.variant
    return ordered[0].variant if ordered else None


async def load_drafts(db: Any, user_id: UUID, lead_id: UUID) -> list[Message]:
    return list(
        (
            await db.scalars(
                select(Message)
                .where(
                    Message.user_id == user_id,
                    Message.lead_id == lead_id,
                    Message.channel == "email",
                    Message.step == 0,
                    Message.status.in_(DRAFT_STATUSES),
                )
                .order_by(Message.variant)
            )
        ).all()
    )


def draft_public(message: Message, recommended: str | None) -> dict[str, Any]:
    return {
        "id": str(message.id),
        "variant": message.variant,
        "subject": scrub_text(message.subject, 500),
        "body": scrub_text(message.body),
        "status": message.status,
        "recommended": bool(recommended and message.variant == recommended),
    }


def run_public(run: PipelineRun) -> dict[str, Any]:
    steps = []
    for entry in run.steps or []:
        steps.append(
            {
                "step": entry.get("step"),
                "agent": entry.get("agent"),
                "label": entry.get("label"),
                "state": entry.get("status"),
                "duration_ms": entry.get("duration_ms"),
            }
        )
    info = run.input_required if isinstance(run.input_required, dict) else None
    input_required = None
    if info and run.status == "input-required":
        input_required = {
            "reason": info.get("reason"),
            "message": info.get("message"),
            "candidates": [
                {"index": i, "name": c.get("name"), "title": c.get("title"), "fit_score": c.get("fit_score")}
                for i, c in enumerate(info.get("candidates") or [])
                if isinstance(c, dict)
            ],
        }
    duration = None
    if run.started_at and run.finished_at:
        duration = int((run.finished_at - run.started_at).total_seconds() * 1000)
    return {
        "id": str(run.id),
        "lead_id": str(run.lead_id),
        "parent_run_id": str(run.parent_run_id) if run.parent_run_id else None,
        "trigger": run.trigger,
        "status": run.status,
        "steps": steps,
        "input_required": input_required,
        "summary": scrub_text(run.summary, 1000),
        "error": scrub_text(run.error, 1000),
        "created_at": run.created_at.isoformat() if run.created_at else None,
        "started_at": run.started_at.isoformat() if run.started_at else None,
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
        "duration_ms": duration,
    }


async def link_run(db: Any, run_id: UUID, key_id: UUID | None, source: str, external_ref: str | None = None) -> None:
    db.add(ApiRunLink(run_id=run_id, api_key_id=key_id, source=source, external_ref=(external_ref or None) and str(external_ref)[:200]))
    await db.commit()


# ---------------------------------------------------------------- A2A messages / parts


def agent_message(text: str, data: Any = None, *, task_id: str | None = None, context_id: str | None = None) -> dict[str, Any]:
    parts: list[dict[str, Any]] = [{"text": text}]
    if data is not None:
        parts.append({"data": data})
    message: dict[str, Any] = {"role": "ROLE_AGENT", "messageId": str(uuid.uuid4()), "parts": parts}
    if task_id:
        message["taskId"] = task_id
    if context_id:
        message["contextId"] = context_id
    return message


def validate_user_message(message: Any) -> dict[str, Any]:
    if not isinstance(message, dict):
        raise RpcError(INVALID_PARAMS, "params.message is required")
    if message.get("role") != "ROLE_USER":
        raise RpcError(INVALID_PARAMS, 'params.message.role must be "ROLE_USER"')
    if not isinstance(message.get("messageId"), str) or not message["messageId"].strip():
        raise RpcError(INVALID_PARAMS, "params.message.messageId is required")
    parts = message.get("parts")
    if not isinstance(parts, list) or not parts:
        raise RpcError(INVALID_PARAMS, "params.message.parts must be a non-empty array")
    for part in parts:
        if not isinstance(part, dict) or not any(k in part for k in ("text", "data", "url", "raw")):
            raise RpcError(INVALID_PARAMS, "Each part needs one of text, data, url or raw")
    return message


def data_parts(message: dict[str, Any]) -> list[dict[str, Any]]:
    return [p["data"] for p in message.get("parts") or [] if isinstance(p, dict) and isinstance(p.get("data"), dict)]


def text_of(message: dict[str, Any]) -> str:
    return " ".join(p["text"] for p in message.get("parts") or [] if isinstance(p, dict) and isinstance(p.get("text"), str))


def read_request(message: dict[str, Any]) -> tuple[str | None, UUID | None, bool]:
    """(domain, campaign_id, campaign_given) from a data part, else the first domain in the text."""
    domain, campaign_id, campaign_given = None, None, False
    for data in data_parts(message):
        if domain is None:
            domain = clean_domain(data.get("domain") or data.get("company_domain"))
        if data.get("campaign_id") is not None and not campaign_given:
            campaign_given = True
            campaign_id = parse_uuid(data.get("campaign_id"))
            if campaign_id is None:
                raise RpcError(INVALID_PARAMS, "campaign_id must be a UUID")
    if domain is None:
        domain = find_domain(text_of(message))
    return domain, campaign_id, campaign_given


def stored_parts(parts: Any) -> list[dict[str, Any]]:
    """agent_messages hold 0.3-style parts ({"kind": "text", "text"}); 1.0 drops kind."""
    out: list[dict[str, Any]] = []
    for part in parts or []:
        if not isinstance(part, dict):
            continue
        if isinstance(part.get("text"), str):
            out.append({"text": scrub(part["text"], 2000) or ""})
        elif "data" in part:
            out.append({"data": part["data"]})
    return out or [{"text": ""}]


# ---------------------------------------------------------------- tasks


async def find_task_root(db: Any, user_id: UUID, task_id: Any) -> PipelineRun | None:
    """A task is a root run this user started through A2A."""
    run_id = parse_uuid(task_id)
    if run_id is None:
        return None
    return await db.scalar(
        select(PipelineRun)
        .join(ApiRunLink, ApiRunLink.run_id == PipelineRun.id)
        .where(PipelineRun.id == run_id, PipelineRun.user_id == user_id, ApiRunLink.source == "a2a")
    )


async def run_chain(db: Any, root: PipelineRun) -> list[PipelineRun]:
    """Root first, then each newest child, following parent_run_id."""
    chain = [root]
    current = root
    while len(chain) < CHAIN_MAX:
        child = await db.scalar(
            select(PipelineRun)
            .where(PipelineRun.parent_run_id == current.id, PipelineRun.user_id == root.user_id)
            .order_by(PipelineRun.created_at.desc())
            .limit(1)
        )
        if child is None:
            break
        chain.append(child)
        current = child
    return chain


def status_time(run: PipelineRun) -> str:
    return iso_utc(run.finished_at or run.started_at or run.created_at or datetime.now(UTC))


def status_message(run: PipelineRun, task_id: str) -> dict[str, Any] | None:
    info = run.input_required if isinstance(run.input_required, dict) else {}
    if run.status == "input-required":
        candidates = [
            {"index": i, "name": c.get("name"), "title": c.get("title"), "fit_score": c.get("fit_score")}
            for i, c in enumerate(info.get("candidates") or [])
            if isinstance(c, dict)
        ]
        text = info.get("message") or run.summary or "Input required"
        if candidates:
            text += ' Reply with a data part {"contact_index": n}, or {"continue": true} to keep the current contact.'
        return agent_message(
            scrub(text, 1000) or "Input required",
            {"reason": info.get("reason"), "candidates": candidates},
            task_id=task_id,
            context_id=task_id,
        )
    if run.status == "failed":
        return agent_message(scrub(run.error or run.summary or "The run failed", 1000) or "", task_id=task_id, context_id=task_id)
    if run.status == "completed" and run.summary:
        return agent_message(scrub(run.summary, 1000) or "", task_id=task_id, context_id=task_id)
    if run.status == "canceled":
        return agent_message(scrub(run.summary or "Canceled", 1000) or "Canceled", task_id=task_id, context_id=task_id)
    if run.status == "running":
        return agent_message(f"Working: {run.current_agent or 'starting'}", task_id=task_id, context_id=task_id)
    return None


async def drafts_artifact(db: Any, run: PipelineRun, task_id: str) -> dict[str, Any] | None:
    lead = await db.get(Lead, run.lead_id)
    if lead is None:
        return None
    drafts = await load_drafts(db, run.user_id, lead.id)
    profile = await db.scalar(select(LeadProfile).where(LeadProfile.lead_id == lead.id))
    persona = profile.persona_profile if profile is not None and isinstance(profile.persona_profile, dict) else {}
    recommended = recommended_variant(drafts)
    return {
        "artifactId": f"{task_id}-drafts",
        "name": "Outreach drafts",
        "description": "Email drafts prepared by Proscout. Nothing was sent; review and send them in Proscout.",
        "parts": [
            {
                "data": {
                    "company": {
                        "name": lead.company_name,
                        "domain": lead.company_domain,
                        "industry": lead.industry,
                        "size": lead.company_size,
                    },
                    "contact": {"name": lead.contact_name, "title": lead.contact_title},
                    "persona_summary": scrub_text(persona.get("persona_summary"), 1000),
                    "recommended_variant": recommended,
                    "drafts": [
                        {"variant": m.variant, "subject": scrub_text(m.subject, 500), "body": scrub_text(m.body)}
                        for m in drafts
                    ],
                }
            }
        ],
    }


def history_message(row: AgentMessage, task_id: str) -> dict[str, Any]:
    return {
        "role": "ROLE_USER" if row.role == "user" else "ROLE_AGENT",
        "messageId": str(row.id),
        "taskId": task_id,
        "contextId": task_id,
        "parts": stored_parts(row.parts),
        "metadata": {"from": row.from_agent, "to": row.to_agent, "kind": row.kind, "state": row.state},
    }


async def build_task(db: Any, root: PipelineRun, history_length: int | None = None) -> dict[str, Any]:
    chain = await run_chain(db, root)
    latest = chain[-1]
    task_id = str(root.id)
    status: dict[str, Any] = {"state": map_state(latest.status), "timestamp": status_time(latest)}
    message = status_message(latest, task_id)
    if message is not None:
        status["message"] = message
    task: dict[str, Any] = {"id": task_id, "contextId": task_id, "status": status}
    if latest.status == "completed":
        artifact = await drafts_artifact(db, latest, task_id)
        if artifact is not None:
            task["artifacts"] = [artifact]
    if history_length is None or history_length > 0:
        limit = min(history_length or HISTORY_MAX, HISTORY_MAX)
        rows = (
            await db.scalars(
                select(AgentMessage)
                .where(AgentMessage.run_id.in_([run.id for run in chain]), AgentMessage.user_id == root.user_id)
                .order_by(AgentMessage.created_at.desc())
                .limit(limit)
            )
        ).all()
        task["history"] = [history_message(row, task_id) for row in reversed(rows)]
    task["metadata"] = {"proscout": {"lead_id": str(latest.lead_id), "run_id": str(latest.id)}}
    return task


def parse_history_length(params: dict[str, Any]) -> int | None:
    value = params.get("historyLength")
    if value is None:
        return None
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise RpcError(INVALID_PARAMS, "historyLength must be a non-negative integer")
    return value
