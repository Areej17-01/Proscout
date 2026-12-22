"""Outbound signed webhooks (Feature 23).

emit_event() queues one delivery per subscribed endpoint; webhook_delivery_loop()
sends them with retries. Payloads carry ids, names and categories only: never
phone numbers, and an email address only on email.sent / reply.received when the
endpoint opted in with include_contact_details.

SSRF: every URL is checked when saved AND right before each delivery. The host is
resolved, every A/AAAA record must be public, and the request is pinned to the
checked address (SNI and certificate checks still use the hostname), so a DNS
answer that changes between the check and the request cannot reach an internal host.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import ipaddress
import json
import logging
import os
import re
import secrets
import socket
import time
import uuid
from datetime import UTC, datetime, timedelta
from time import perf_counter
from typing import Any
from urllib.parse import urlsplit, urlunsplit
from uuid import UUID

import httpx
from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String, Text, delete, func, select, text
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.types import JSON

from database.connection import AsyncSessionLocal, Base
from database.models import Campaign, Lead, Message, PipelineRun

logger = logging.getLogger(__name__)

SECRET_PREFIX = "pws_"
USER_AGENT = "Proscout-Webhooks/1"
TIMEOUT_SECONDS = 10.0
MAX_RESPONSE_BYTES = 64 * 1024
LOOP_INTERVAL_SECONDS = 10
BATCH_LIMIT = 20
LEASE = timedelta(minutes=2)
BACKOFF = (timedelta(minutes=1), timedelta(minutes=5), timedelta(minutes=30), timedelta(hours=2), timedelta(hours=6))
MAX_ATTEMPTS = 5
DISABLE_AFTER_FAILURES = 10
PRUNE_AFTER = timedelta(days=14)
PRUNE_EVERY_SECONDS = 24 * 3600
URL_MAX = 2000
DESCRIPTION_MAX = 200
ERROR_MAX = 300
COMPANIES_MAX = 5
DELIVERY_STATUSES = ("pending", "success", "failed", "abandoned")
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PHONE_RE = re.compile(r"\+?\d[\d\s().-]{7,}\d")

EVENT_TYPES: dict[str, str] = {
    "email.sent": "An email (first email or follow-up) was sent",
    "followup.ready": "A follow-up draft is waiting for your approval",
    "reply.received": "A lead replied (email or WhatsApp)",
    "outcome.meeting_booked": "A lead was marked meeting booked",
    "outcome.lost": "A lead was marked lost",
    "contact.unsubscribed": "A contact unsubscribed; their sequence stopped",
    "send.problem": "An email could not be sent (limit, bounce or provider error)",
    "pipeline.completed": "A pipeline run finished and drafts are ready",
    "pipeline.failed": "A pipeline run failed",
    "pipeline.input_required": "A pipeline run paused and needs your input",
    "signals.detected": "The signal watcher found new buying signals",
    "webhook.test": "A test event sent from Settings",
}
CONTACT_EMAIL_EVENTS = ("email.sent", "reply.received")
NOTIFIER_EVENT_MAP = {
    "email_sent": "email.sent",
    "followup_ready": "followup.ready",
    "unsubscribed": "contact.unsubscribed",
    "send_problem": "send.problem",
}
OUTCOME_EVENT_MAP = {"replied": "reply.received", "meeting_booked": "outcome.meeting_booked", "lost": "outcome.lost"}
PIPELINE_EVENT_MAP = {
    "completed": "pipeline.completed",
    "failed": "pipeline.failed",
    "input-required": "pipeline.input_required",
}
DATA_KEYS = (
    "lead_id", "company_name", "company_domain", "contact_name", "contact_title", "campaign_id", "campaign_name",
    "subject", "step", "variant", "outcome", "run_id", "trigger", "drafts_count", "signals_count", "companies",
    "reason", "message",
)

_tasks: set[asyncio.Task] = set()
_wake = asyncio.Event()
_last_prune = 0.0


# ---------------------------------------------------------------- tables


class WebhookEndpoint(Base):
    __tablename__ = "webhook_endpoints"
    __table_args__ = {"extend_existing": True}

    id = Column(PG_UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    user_id = Column(PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    url = Column(Text, nullable=False)
    description = Column(String(200), nullable=True)
    secret = Column(String(100), nullable=False)
    events = Column(JSON, nullable=False, default=list)
    include_contact_details = Column(Boolean, nullable=False, default=False, server_default=text("false"))
    enabled = Column(Boolean, nullable=False, default=True, server_default=text("true"))
    disabled_reason = Column(String(300), nullable=True)
    failure_streak = Column(Integer, nullable=False, default=0, server_default="0")
    last_success_at = Column(DateTime(timezone=True), nullable=True)
    last_failure_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())


class WebhookDelivery(Base):
    __tablename__ = "webhook_deliveries"
    __table_args__ = {"extend_existing": True}

    id = Column(PG_UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    endpoint_id = Column(
        PG_UUID(as_uuid=True), ForeignKey("webhook_endpoints.id", ondelete="CASCADE"), nullable=False
    )
    event_id = Column(PG_UUID(as_uuid=True), nullable=False)
    event_type = Column(String(50), nullable=False)
    payload = Column(JSON, nullable=False)
    status = Column(String(20), nullable=False, default="pending", server_default="pending")
    attempts = Column(Integer, nullable=False, default=0, server_default="0")
    next_attempt_at = Column(DateTime(timezone=True), nullable=True)
    response_status = Column(Integer, nullable=True)
    response_ms = Column(Integer, nullable=True)
    error = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    delivered_at = Column(DateTime(timezone=True), nullable=True)


class WebhookError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


# ---------------------------------------------------------------- settings


def delivery_enabled() -> bool:
    return (os.getenv("WEBHOOK_DELIVERY_ENABLED") or "true").strip().lower() in ("1", "true", "yes", "on")


def max_endpoints() -> int:
    try:
        return max(int(os.getenv("WEBHOOK_MAX_ENDPOINTS", "5")), 1)
    except ValueError:
        return 5


def is_development() -> bool:
    return (os.getenv("ENVIRONMENT") or "development").strip().lower() == "development"


def new_secret() -> str:
    return SECRET_PREFIX + secrets.token_urlsafe(32)


def utc_now() -> datetime:
    return datetime.now(UTC)


def iso_utc(when: datetime | None = None) -> str:
    when = (when or utc_now()).astimezone(UTC)
    return when.strftime("%Y-%m-%dT%H:%M:%S.") + f"{when.microsecond // 1000:03d}Z"


DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")


def _phone_or_keep(match: re.Match[str]) -> str:
    """Phone-like runs of 9+ digits become [number]; dates and short numbers stay."""
    run = match.group(0)
    if DATE_RE.search(run) or sum(ch.isdigit() for ch in run) < 9:
        return run
    return "[number]"


def scrub(text_value: Any, limit: int = ERROR_MAX) -> str | None:
    """Remove email addresses and phone numbers from free text."""
    if text_value is None:
        return None
    value = EMAIL_RE.sub("[email]", str(text_value))
    value = PHONE_RE.sub(_phone_or_keep, value)
    return " ".join(value.split())[:limit] or None


# ---------------------------------------------------------------- signing


def sign(secret: str, timestamp: int, raw_body: bytes) -> str:
    message = f"{timestamp}.".encode() + raw_body
    return hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()


def signature_header(secret: str, timestamp: int, raw_body: bytes) -> str:
    return f"t={timestamp},v1={sign(secret, timestamp, raw_body)}"


def encode_payload(payload: dict[str, Any]) -> bytes:
    return json.dumps(payload, separators=(",", ":"), ensure_ascii=False, default=str).encode("utf-8")


# ---------------------------------------------------------------- SSRF guard


DEV_LOCAL_HOSTS = ("localhost", "127.0.0.1")


def _ip_is_public(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address):
        mapped = ip.ipv4_mapped or ip.sixtofour
        if mapped is not None:
            return _ip_is_public(mapped)
        if ip.teredo is not None:
            return False
    return not (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
        or (isinstance(ip, ipaddress.IPv6Address) and ip.is_site_local)
        or not ip.is_global
    )


def check_url_shape(url: str) -> tuple[Any, bool]:
    """Static checks. Returns (parts, dev_local). Raises WebhookError(422)."""
    url = (url or "").strip()
    if not url:
        raise WebhookError(422, "Enter a URL")
    if len(url) > URL_MAX:
        raise WebhookError(422, "URL is too long")
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        raise WebhookError(422, "That is not a valid URL") from None
    host = (parts.hostname or "").lower().rstrip(".")
    if parts.scheme not in ("https", "http") or not host:
        raise WebhookError(422, "Use an https:// URL")
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise WebhookError(422, "URLs with a username or password are not allowed")
    if port is not None and not 1 <= port <= 65535:
        raise WebhookError(422, "That is not a valid URL")
    dev_local = is_development() and host in DEV_LOCAL_HOSTS
    if parts.scheme == "http" and not dev_local:
        raise WebhookError(422, "Use an https:// URL (http is only allowed for localhost in development)")
    return parts, dev_local


async def resolve_public(host: str, port: int) -> list[str]:
    """All A/AAAA records; every one must be public. Raises WebhookError(422)."""
    try:
        literal = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        literal = None
    if literal is not None:
        addresses = [str(literal)]
    else:
        try:
            infos = await asyncio.wait_for(
                asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM), timeout=5
            )
        except (OSError, TimeoutError):
            raise WebhookError(422, "That host name does not resolve") from None
        addresses = sorted({info[4][0].split("%")[0] for info in infos})
    if not addresses:
        raise WebhookError(422, "That host name does not resolve")
    for address in addresses:
        if not _ip_is_public(ipaddress.ip_address(address)):
            raise WebhookError(422, "That URL points to a private or internal address, which is not allowed")
    return addresses


async def validate_webhook_url(url: str) -> dict[str, Any]:
    """Run when an endpoint is saved and before every delivery."""
    parts, dev_local = check_url_shape(url)
    host = (parts.hostname or "").lower().rstrip(".")
    port = parts.port or (443 if parts.scheme == "https" else 80)
    if dev_local:
        return {"url": url.strip(), "parts": parts, "host": host, "port": port, "addresses": [], "dev_local": True}
    addresses = await resolve_public(host, port)
    return {"url": url.strip(), "parts": parts, "host": host, "port": port, "addresses": addresses, "dev_local": False}


def pinned_request(checked: dict[str, Any]) -> tuple[str, dict[str, str], dict[str, Any]]:
    """(url with the checked IP, extra headers, httpx extensions)."""
    parts = checked["parts"]
    if checked["dev_local"] or not checked["addresses"]:
        return checked["url"], {}, {}
    ip = checked["addresses"][0]
    host_for_url = f"[{ip}]" if ":" in ip else ip
    netloc = host_for_url + (f":{parts.port}" if parts.port else "")
    url = urlunsplit((parts.scheme, netloc, parts.path or "/", parts.query, ""))
    host_header = checked["host"] + (f":{parts.port}" if parts.port else "")
    extensions = {"sni_hostname": checked["host"]} if parts.scheme == "https" else {}
    return url, {"Host": host_header}, extensions


# ---------------------------------------------------------------- event data


async def _lead_context(db: Any, lead: Lead | None) -> dict[str, Any]:
    if lead is None:
        return {}
    campaign_name = None
    if lead.campaign_id:
        campaign_name = await db.scalar(select(Campaign.name).where(Campaign.id == lead.campaign_id))
    return {
        "lead_id": str(lead.id),
        "company_name": lead.company_name,
        "company_domain": lead.company_domain,
        "contact_name": lead.contact_name,
        "contact_title": lead.contact_title,
        "campaign_id": str(lead.campaign_id) if lead.campaign_id else None,
        "campaign_name": campaign_name,
    }


def clean_data(data: dict[str, Any]) -> dict[str, Any]:
    """Whitelist keys; scrub free text. contact_email is handled per endpoint."""
    out: dict[str, Any] = {}
    for key in DATA_KEYS:
        if key not in data or data[key] is None:
            continue
        value = data[key]
        if key in ("reason", "message", "subject"):
            value = scrub(value, 500 if key == "subject" else ERROR_MAX)
        elif key == "companies":
            value = [scrub(v, 120) for v in list(value)[:COMPANIES_MAX] if v]
        elif isinstance(value, UUID):
            value = str(value)
        out[key] = value
    return out


def envelope(event_id: UUID, event_type: str, data: dict[str, Any], created_at: datetime | None = None) -> dict[str, Any]:
    return {"id": str(event_id), "type": event_type, "created_at": iso_utc(created_at), "data": data}


def subscribed(endpoint: WebhookEndpoint, event_type: str) -> bool:
    return event_type == "webhook.test" or event_type in (endpoint.events or [])


async def emit_event(user_id: Any, event_type: str, data: dict[str, Any] | None = None) -> int:
    """Queue a pending delivery per enabled, subscribed endpoint. Returns how many."""
    if event_type not in EVENT_TYPES:
        raise ValueError(f"Unknown webhook event {event_type}")
    user_uuid = UUID(str(user_id))
    raw = dict(data or {})
    contact_email = raw.pop("contact_email", None)
    async with AsyncSessionLocal() as db:
        endpoints = (
            await db.scalars(
                select(WebhookEndpoint).where(WebhookEndpoint.user_id == user_uuid, WebhookEndpoint.enabled.is_(True))
            )
        ).all()
        targets = [e for e in endpoints if subscribed(e, event_type)]
        if not targets:
            return 0
        if raw.get("campaign_id") and not raw.get("campaign_name"):
            raw["campaign_name"] = await db.scalar(
                select(Campaign.name).where(Campaign.id == UUID(str(raw["campaign_id"])), Campaign.user_id == user_uuid)
            )
        base = clean_data(raw)
        event_id, now = uuid.uuid4(), utc_now()
        for endpoint in targets:
            payload_data = dict(base)
            if endpoint.include_contact_details and event_type in CONTACT_EMAIL_EVENTS and contact_email:
                payload_data["contact_email"] = str(contact_email)
            db.add(
                WebhookDelivery(
                    endpoint_id=endpoint.id,
                    event_id=event_id,
                    event_type=event_type,
                    payload=envelope(event_id, event_type, payload_data, now),
                    status="pending",
                    attempts=0,
                    next_attempt_at=now,
                )
            )
        await db.commit()
    _wake.set()
    logger.info("[Webhook] queued event=%s endpoints=%s", event_type, len(targets))
    return len(targets)


def _schedule(coro: Any, label: str) -> None:
    try:
        task = asyncio.get_running_loop().create_task(coro)
        _tasks.add(task)
        task.add_done_callback(_tasks.discard)
    except Exception as exc:  # noqa: BLE001
        coro.close()
        logger.info("[Webhook] skipped %s: could not schedule (%s)", label, type(exc).__name__)


async def _safe(coro: Any, label: str) -> None:
    try:
        await coro
    except Exception as exc:  # noqa: BLE001
        logger.info("[Webhook] emit failed %s: %s", label, type(exc).__name__)


def emit_event_bg(user_id: Any, event_type: str, data: dict[str, Any] | None = None) -> None:
    """Fire-and-forget. Never raises."""
    _schedule(_safe(emit_event(user_id, event_type, data), event_type), event_type)


# ---------------------------------------------------------------- hooks


async def _from_notifier(event: str, user_id: Any, data: dict[str, Any]) -> None:
    event_type = OUTCOME_EVENT_MAP.get(data.get("outcome")) if event == "outcome" else NOTIFIER_EVENT_MAP.get(event)
    if event_type is None:
        return
    async with AsyncSessionLocal() as db:
        message = None
        if data.get("message_id"):
            message = await db.get(Message, UUID(str(data["message_id"])))
        lead_id = data.get("lead_id") or (message.lead_id if message is not None else None)
        lead = await db.get(Lead, UUID(str(lead_id))) if lead_id else None
        owner = user_id or (lead.user_id if lead is not None else None) or (message.user_id if message else None)
        if owner is None:
            return
        if lead is not None and str(lead.user_id) != str(owner):
            return
        out = await _lead_context(db, lead)
        if event == "email_sent" and message is not None:
            out.update(subject=message.subject, step=int(message.step or 0), variant=message.variant)
        elif event == "followup_ready":
            out["step"] = data.get("step")
            if data.get("sequence_id"):
                out["subject"] = await db.scalar(
                    select(Message.subject).where(
                        Message.sequence_id == UUID(str(data["sequence_id"])),
                        Message.step == int(data.get("step") or 0),
                        Message.status == "draft",
                    ).limit(1)
                )
        elif event == "outcome":
            out["outcome"] = data.get("outcome")
        elif event == "send_problem":
            out["reason"] = data.get("reason")
        if event_type in CONTACT_EMAIL_EVENTS and lead is not None and lead.contact_email:
            out["contact_email"] = lead.contact_email
    await emit_event(owner, event_type, out)


def emit_notifier_event_bg(event: str, user_id: Any, data: dict[str, Any] | None = None) -> None:
    """Hook in services.notifier.notify_bg. Runs whether or not Slack is connected."""
    _schedule(_safe(_from_notifier(event, user_id, dict(data or {})), event), event)


async def _from_pipeline(run_id: Any, status: str | None) -> None:
    event_type = PIPELINE_EVENT_MAP.get(status or "")
    if event_type is None:
        return
    async with AsyncSessionLocal() as db:
        run = await db.get(PipelineRun, UUID(str(run_id)))
        if run is None:
            return
        lead = await db.get(Lead, run.lead_id)
        out = await _lead_context(db, lead)
        out.update(run_id=str(run.id), trigger=run.trigger)
        if status == "completed":
            out["drafts_count"] = int(
                await db.scalar(
                    select(func.count(Message.id)).where(
                        Message.lead_id == run.lead_id, Message.channel == "email", Message.step == 0,
                        Message.status.in_(("draft", "approved")),
                    )
                )
                or 0
            )
        elif status == "failed":
            out["reason"] = run.error
        else:
            out["reason"] = run.summary
        user_id = run.user_id
    await emit_event(user_id, event_type, out)


def emit_pipeline_event_bg(run_id: Any, status: str | None) -> None:
    """Hook in orchestrator.runner.finalize_run."""
    if status in PIPELINE_EVENT_MAP:
        _schedule(_safe(_from_pipeline(run_id, status), f"pipeline.{status}"), "pipeline")


def emit_signals_event_bg(user_id: Any, campaign_id: Any, companies: list[str]) -> None:
    """Hook in agents.signal_watcher after new signals are saved."""
    if companies:
        emit_event_bg(
            user_id,
            "signals.detected",
            {"campaign_id": str(campaign_id), "signals_count": len(companies), "companies": companies[:COMPANIES_MAX]},
        )


# ---------------------------------------------------------------- delivery


async def post_signed(endpoint_url: str, secret: str, delivery_id: UUID, payload: dict[str, Any]) -> dict[str, Any]:
    """One HTTP attempt. Returns {status_code, ms, error}. Never raises."""
    started = perf_counter()
    try:
        checked = await validate_webhook_url(endpoint_url)
    except WebhookError as exc:
        return {"status_code": None, "ms": 0, "error": f"Blocked: {exc.message}"}
    raw = encode_payload(payload)
    timestamp = int(time.time())
    url, extra_headers, extensions = pinned_request(checked)
    headers = {
        "Content-Type": "application/json",
        "User-Agent": USER_AGENT,
        "X-Proscout-Event": str(payload.get("type")),
        "X-Proscout-Delivery": str(delivery_id),
        "X-Proscout-Signature": signature_header(secret, timestamp, raw),
        **extra_headers,
    }
    try:
        async with httpx.AsyncClient(follow_redirects=False, timeout=TIMEOUT_SECONDS) as client:
            request = client.build_request("POST", url, content=raw, headers=headers, extensions=extensions)
            response = await client.send(request, stream=True)
            try:
                received = 0
                async for chunk in response.aiter_raw():
                    received += len(chunk)
                    if received >= MAX_RESPONSE_BYTES:
                        break
            finally:
                await response.aclose()
        ms = int((perf_counter() - started) * 1000)
        status_code = response.status_code
        if 200 <= status_code < 300:
            return {"status_code": status_code, "ms": ms, "error": None}
        if 300 <= status_code < 400:
            return {"status_code": status_code, "ms": ms, "error": f"HTTP {status_code}: redirects are not followed"}
        return {"status_code": status_code, "ms": ms, "error": f"HTTP {status_code}"}
    except httpx.TimeoutException:
        return {"status_code": None, "ms": int((perf_counter() - started) * 1000), "error": "Timed out after 10s"}
    except httpx.HTTPError as exc:
        return {
            "status_code": None,
            "ms": int((perf_counter() - started) * 1000),
            "error": f"Connection failed ({type(exc).__name__})",
        }


def next_delay(attempts: int) -> timedelta | None:
    """Delay before the next try after `attempts` failed attempts, or None to give up."""
    if attempts >= MAX_ATTEMPTS:
        return None
    return BACKOFF[min(attempts, len(BACKOFF)) - 1]


async def deliver(delivery_id: UUID, *, retry_on_failure: bool = True) -> dict[str, Any]:
    """Send one delivery now and record the result. The caller has leased the row."""
    async with AsyncSessionLocal() as db:
        delivery = await db.get(WebhookDelivery, delivery_id)
        if delivery is None:
            return {"status_code": None, "ms": 0, "error": "Delivery not found"}
        endpoint = await db.get(WebhookEndpoint, delivery.endpoint_id)
        if endpoint is None or not endpoint.enabled:
            delivery.status = "abandoned"
            delivery.error = "Endpoint disabled"
            delivery.next_attempt_at = None
            await db.commit()
            return {"status_code": None, "ms": 0, "error": "Endpoint disabled"}
        url, secret, payload = endpoint.url, endpoint.secret, dict(delivery.payload or {})

    result = await post_signed(url, secret, delivery_id, payload)

    async with AsyncSessionLocal() as db:
        delivery = await db.get(WebhookDelivery, delivery_id)
        endpoint = await db.get(WebhookEndpoint, delivery.endpoint_id) if delivery else None
        if delivery is None or endpoint is None:
            return result
        now = utc_now()
        delivery.attempts = int(delivery.attempts or 0) + 1
        delivery.response_status = result["status_code"]
        delivery.response_ms = result["ms"]
        delivery.error = result["error"]
        if result["error"] is None:
            delivery.status = "success"
            delivery.delivered_at = now
            delivery.next_attempt_at = None
            endpoint.failure_streak = 0
            endpoint.last_success_at = now
        else:
            endpoint.failure_streak = int(endpoint.failure_streak or 0) + 1
            endpoint.last_failure_at = now
            delay = next_delay(delivery.attempts) if retry_on_failure else None
            if not retry_on_failure:
                delivery.status = "failed"
                delivery.next_attempt_at = None
            elif delay is None:
                delivery.status = "abandoned"
                delivery.next_attempt_at = None
            else:
                delivery.status = "pending"
                delivery.next_attempt_at = now + delay
            if result["status_code"] == 410:
                endpoint.enabled = False
                endpoint.disabled_reason = "Endpoint returned 410 Gone"
            elif endpoint.failure_streak >= DISABLE_AFTER_FAILURES and endpoint.enabled:
                endpoint.enabled = False
                endpoint.disabled_reason = (
                    f"Disabled after {DISABLE_AFTER_FAILURES} failed deliveries in a row (last: {result['error']})"
                )[:300]
            if not endpoint.enabled:
                logger.info("[Webhook] endpoint=%s disabled: %s", endpoint.id, endpoint.disabled_reason)
        status_value, attempt, event_type = delivery.status, delivery.attempts, delivery.event_type
        await db.commit()
    logger.info("[Webhook] delivery=%s event=%s status=%s attempt=%s", delivery_id, event_type, status_value, attempt)
    return {**result, "status": status_value, "attempts": attempt}


async def claim_due(limit: int = BATCH_LIMIT) -> list[UUID]:
    """Lease due pending deliveries (FOR UPDATE SKIP LOCKED) so no other worker takes them."""
    now = utc_now()
    async with AsyncSessionLocal() as db:
        rows = (
            await db.scalars(
                select(WebhookDelivery)
                .where(WebhookDelivery.status == "pending", WebhookDelivery.next_attempt_at <= now)
                .order_by(WebhookDelivery.next_attempt_at)
                .limit(limit)
                .with_for_update(skip_locked=True)
            )
        ).all()
        for row in rows:
            row.next_attempt_at = now + LEASE
        ids = [row.id for row in rows]
        await db.commit()
    return ids


async def prune_old() -> int:
    async with AsyncSessionLocal() as db:
        result = await db.execute(delete(WebhookDelivery).where(WebhookDelivery.created_at < utc_now() - PRUNE_AFTER))
        await db.commit()
    return int(result.rowcount or 0)


async def run_once() -> int:
    global _last_prune
    ids = await claim_due()
    if ids:
        await asyncio.gather(*(deliver(delivery_id) for delivery_id in ids), return_exceptions=True)
    if time.monotonic() - _last_prune >= PRUNE_EVERY_SECONDS or not _last_prune:
        _last_prune = time.monotonic()
        pruned = await prune_old()
        if pruned:
            logger.info("[Webhook] pruned %s deliveries older than 14 days", pruned)
    return len(ids)


async def webhook_delivery_loop() -> None:
    logger.info("[Webhook] delivery loop started, every %ss", LOOP_INTERVAL_SECONDS)
    while True:
        try:
            await run_once()
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            logger.exception("[Webhook] delivery tick failed")
        _wake.clear()
        try:
            await asyncio.wait_for(_wake.wait(), timeout=LOOP_INTERVAL_SECONDS)
            await asyncio.sleep(0.5)  # let a burst of events queue up together
        except TimeoutError:
            pass


# ---------------------------------------------------------------- endpoint helpers (UI)


def endpoint_health(endpoint: WebhookEndpoint) -> str:
    if not endpoint.enabled:
        return "disabled"
    return "failing" if int(endpoint.failure_streak or 0) > 0 else "healthy"


def endpoint_public(endpoint: WebhookEndpoint) -> dict[str, Any]:
    return {
        "id": str(endpoint.id),
        "url": endpoint.url,
        "description": endpoint.description,
        "events": list(endpoint.events or []),
        "include_contact_details": bool(endpoint.include_contact_details),
        "enabled": bool(endpoint.enabled),
        "disabled_reason": endpoint.disabled_reason,
        "failure_streak": int(endpoint.failure_streak or 0),
        "health": endpoint_health(endpoint),
        "last_success_at": endpoint.last_success_at.isoformat() if endpoint.last_success_at else None,
        "last_failure_at": endpoint.last_failure_at.isoformat() if endpoint.last_failure_at else None,
        "created_at": endpoint.created_at.isoformat() if endpoint.created_at else None,
    }


def delivery_public(delivery: WebhookDelivery) -> dict[str, Any]:
    return {
        "id": str(delivery.id),
        "event_id": str(delivery.event_id),
        "event_type": delivery.event_type,
        "status": delivery.status,
        "attempts": int(delivery.attempts or 0),
        "next_attempt_at": delivery.next_attempt_at.isoformat() if delivery.next_attempt_at else None,
        "response_status": delivery.response_status,
        "response_ms": delivery.response_ms,
        "error": delivery.error,
        "payload": delivery.payload,
        "created_at": delivery.created_at.isoformat() if delivery.created_at else None,
        "delivered_at": delivery.delivered_at.isoformat() if delivery.delivered_at else None,
    }


def clean_events(events: Any) -> list[str]:
    if not isinstance(events, list) or not events:
        raise WebhookError(422, "Pick at least one event")
    unknown = [e for e in events if e not in EVENT_TYPES or e == "webhook.test"]
    if unknown:
        raise WebhookError(422, f"Unknown event: {str(unknown[0])[:50]}")
    return [e for e in EVENT_TYPES if e in events]


SAMPLE_LEAD = {
    "lead_id": "8a7f6c1e-1b2c-4d3e-9f00-112233445566",
    "company_name": "Example Co",
    "company_domain": "example.com",
    "contact_name": "Jordan Lee",
    "contact_title": "VP Sales",
    "campaign_id": "3c2b1a00-aaaa-4bbb-8ccc-000000000001",
    "campaign_name": "Q1 SaaS founders",
}
SAMPLE_DATA: dict[str, dict[str, Any]] = {
    "email.sent": {**SAMPLE_LEAD, "subject": "Quick question about Example Co", "step": 0, "variant": "A"},
    "followup.ready": {**SAMPLE_LEAD, "subject": "Re: Quick question", "step": 1},
    "reply.received": {**SAMPLE_LEAD, "outcome": "replied"},
    "outcome.meeting_booked": {**SAMPLE_LEAD, "outcome": "meeting_booked"},
    "outcome.lost": {**SAMPLE_LEAD, "outcome": "lost"},
    "contact.unsubscribed": dict(SAMPLE_LEAD),
    "send.problem": {**SAMPLE_LEAD, "reason": "Daily limit reached (50 of 50)"},
    "pipeline.completed": {**SAMPLE_LEAD, "run_id": "5d4c3b2a-0000-4000-8000-000000000002", "trigger": "api", "drafts_count": 3},
    "pipeline.failed": {**SAMPLE_LEAD, "run_id": "5d4c3b2a-0000-4000-8000-000000000002", "trigger": "manual", "reason": "Research timed out"},
    "pipeline.input_required": {
        **SAMPLE_LEAD, "run_id": "5d4c3b2a-0000-4000-8000-000000000002", "trigger": "a2a",
        "reason": "Several plausible contacts. Pick who to reach, then continue.",
    },
    "signals.detected": {
        "campaign_id": SAMPLE_LEAD["campaign_id"], "campaign_name": SAMPLE_LEAD["campaign_name"],
        "signals_count": 2, "companies": ["Example Co", "Acme Analytics"],
    },
    "webhook.test": {"message": "This is a test event from Proscout"},
}


def event_catalog() -> list[dict[str, Any]]:
    sample_id = UUID("00000000-0000-4000-8000-000000000000")
    sample_time = datetime(2026, 1, 15, 9, 30, tzinfo=UTC)
    return [
        {
            "type": event_type,
            "description": description,
            "contact_email_optional": event_type in CONTACT_EMAIL_EVENTS,
            "sample": envelope(sample_id, event_type, SAMPLE_DATA[event_type], sample_time),
        }
        for event_type, description in EVENT_TYPES.items()
    ]
