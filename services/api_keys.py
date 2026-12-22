"""API keys for the Public API and the A2A server (Feature 23).

A key is "psk_" + 32 random bytes (urlsafe base64). Only its SHA-256 hash and a
12-character prefix are stored; the full key is shown once at creation. Every
request re-reads the key row, so a revoked key stops working immediately.
Keys can read and prepare; nothing here can send, approve or delete.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import os
import secrets
import time
import uuid
from collections import deque
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from fastapi import Request
from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, func, select, text, update
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.types import JSON

from database.connection import AsyncSessionLocal, Base
from database.models import Campaign

logger = logging.getLogger(__name__)

KEY_PREFIX = "psk_"
PREFIX_LENGTH = 12
MAX_ACTIVE_KEYS = 10
NAME_MAX = 100
EXPIRY_CHOICES = (None, 7, 30, 90, 365)
USAGE_FLUSH_SECONDS = 60
RATE_WINDOW_SECONDS = 60.0

SCOPES: dict[str, str] = {
    "leads:read": "List and read leads and campaigns (never email addresses or phone numbers)",
    "leads:write": "Create leads (duplicates by domain are returned, not created twice)",
    "pipeline:run": "Start the research and drafting pipeline and read its runs",
    "drafts:read": "Read the email drafts the pipeline prepared (it can never send them)",
    "a2a:invoke": "Let other AI agents use Proscout through the A2A endpoint",
}


# ---------------------------------------------------------------- tables


class ApiKey(Base):
    __tablename__ = "api_keys"
    __table_args__ = {"extend_existing": True}

    id = Column(PG_UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    user_id = Column(PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    name = Column(String(100), nullable=False)
    key_prefix = Column(String(20), nullable=False, unique=True)
    key_hash = Column(String(64), nullable=False)
    scopes = Column(JSON, nullable=False, default=list)
    default_campaign_id = Column(
        PG_UUID(as_uuid=True), ForeignKey("campaigns.id", ondelete="SET NULL"), nullable=True
    )
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    last_used_at = Column(DateTime(timezone=True), nullable=True)
    expires_at = Column(DateTime(timezone=True), nullable=True)
    revoked_at = Column(DateTime(timezone=True), nullable=True)
    request_count = Column(Integer, nullable=False, default=0, server_default="0")


class ApiRunLink(Base):
    """Which pipeline runs were started through the Public API or A2A, and by which key."""

    __tablename__ = "api_run_links"
    __table_args__ = {"extend_existing": True}

    run_id = Column(
        PG_UUID(as_uuid=True), ForeignKey("pipeline_runs.id", ondelete="CASCADE"), primary_key=True
    )
    api_key_id = Column(PG_UUID(as_uuid=True), ForeignKey("api_keys.id", ondelete="SET NULL"), nullable=True)
    source = Column(String(20), nullable=False)  # public_api | a2a
    external_ref = Column(String(200), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())


# ---------------------------------------------------------------- errors


class ApiError(Exception):
    """Rendered as {"error": {"code", "message"}} by the Public API and A2A."""

    def __init__(self, status: int, code: str, message: str, headers: dict[str, str] | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.headers = headers or {}

    def body(self) -> dict[str, Any]:
        return {"error": {"code": self.code, "message": self.message}}


@dataclass
class Principal:
    user_id: UUID
    key_id: UUID
    scopes: list[str]
    default_campaign_id: UUID | None
    name: str
    prefix: str = ""


# ---------------------------------------------------------------- settings


def rate_limit_per_min() -> int:
    try:
        return max(int(os.getenv("PUBLIC_API_RATE_LIMIT_PER_MIN", "60")), 1)
    except ValueError:
        return 60


# ---------------------------------------------------------------- key material


def generate_key() -> str:
    return KEY_PREFIX + secrets.token_urlsafe(32)


def hash_key(full_key: str) -> str:
    return hashlib.sha256(full_key.encode("utf-8")).hexdigest()


def key_prefix(full_key: str) -> str:
    return full_key[:PREFIX_LENGTH]


def looks_like_key(token: str | None) -> bool:
    return bool(token) and token.startswith(KEY_PREFIX) and 30 <= len(token) <= 100 and token.isascii()


def clean_scopes(scopes: Any) -> list[str]:
    if not isinstance(scopes, list) or not scopes:
        raise ApiError(422, "invalid_scopes", "Pick at least one scope")
    unknown = [s for s in scopes if s not in SCOPES]
    if unknown:
        raise ApiError(422, "invalid_scopes", f"Unknown scope: {str(unknown[0])[:40]}")
    return [s for s in SCOPES if s in scopes]  # stable order, no duplicates


def is_active(row: ApiKey, now: datetime | None = None) -> bool:
    now = now or datetime.now(UTC)
    return row.revoked_at is None and (row.expires_at is None or row.expires_at > now)


# ---------------------------------------------------------------- create / verify


async def create_key(
    user_id: UUID,
    name: str,
    scopes: list[str],
    default_campaign_id: UUID | None = None,
    expires_in_days: int | None = None,
) -> tuple[ApiKey, str]:
    """Returns (row, full_key). The full key is never stored and never shown again."""
    name = (name or "").strip()
    if not name:
        raise ApiError(422, "invalid_name", "Give the key a name")
    if len(name) > NAME_MAX:
        raise ApiError(422, "invalid_name", f"Name must be {NAME_MAX} characters or fewer")
    scopes = clean_scopes(scopes)
    if expires_in_days not in EXPIRY_CHOICES:
        raise ApiError(422, "invalid_expiry", "Expiry must be 7, 30, 90 or 365 days, or never")
    now = datetime.now(UTC)
    async with AsyncSessionLocal() as db:
        if default_campaign_id is not None:
            owned = await db.scalar(
                select(Campaign.id).where(Campaign.id == default_campaign_id, Campaign.user_id == user_id)
            )
            if owned is None:
                raise ApiError(404, "not_found", "Campaign not found")
        rows = (await db.scalars(select(ApiKey).where(ApiKey.user_id == user_id, ApiKey.revoked_at.is_(None)))).all()
        if sum(1 for row in rows if is_active(row, now)) >= MAX_ACTIVE_KEYS:
            raise ApiError(409, "too_many_keys", f"You can have up to {MAX_ACTIVE_KEYS} active keys. Revoke one first.")
        for _ in range(5):  # the prefix is unique; a collision is astronomically unlikely
            full = generate_key()
            prefix = key_prefix(full)
            if await db.scalar(select(ApiKey.id).where(ApiKey.key_prefix == prefix)) is None:
                break
        else:  # pragma: no cover
            raise ApiError(500, "internal", "Could not create a key; try again")
        row = ApiKey(
            user_id=user_id,
            name=name,
            key_prefix=prefix,
            key_hash=hash_key(full),
            scopes=scopes,
            default_campaign_id=default_campaign_id,
            expires_at=now + timedelta(days=expires_in_days) if expires_in_days else None,
            request_count=0,
        )
        db.add(row)
        await db.commit()
    logger.info("[PublicAPI] key created prefix=%s scopes=%s", prefix, ",".join(scopes))
    return row, full


async def verify_key(token: str | None) -> Principal | None:
    """None for a missing, malformed, unknown, revoked or expired key."""
    if not looks_like_key(token):
        return None
    async with AsyncSessionLocal() as db:
        row = await db.scalar(select(ApiKey).where(ApiKey.key_prefix == key_prefix(token)))
    if row is None or not hmac.compare_digest(row.key_hash, hash_key(token)):
        return None
    if not is_active(row):
        return None
    return Principal(
        user_id=row.user_id,
        key_id=row.id,
        scopes=list(row.scopes or []),
        default_campaign_id=row.default_campaign_id,
        name=row.name,
        prefix=row.key_prefix,
    )


async def revoke_key(user_id: UUID, key_id: UUID) -> ApiKey:
    async with AsyncSessionLocal() as db:
        row = await db.scalar(select(ApiKey).where(ApiKey.id == key_id, ApiKey.user_id == user_id))
        if row is None:
            raise ApiError(404, "not_found", "Key not found")
        if row.revoked_at is None:
            row.revoked_at = datetime.now(UTC)
            await db.commit()
    _limiter.forget(key_id)
    logger.info("[PublicAPI] key revoked prefix=%s", row.key_prefix)
    return row


# ---------------------------------------------------------------- rate limit + usage


@dataclass
class _Usage:
    pending: int = 0
    last_flush: float = 0.0


class SlidingWindowLimiter:
    """In-memory, per process. Good enough for one app instance."""

    def __init__(self) -> None:
        self._hits: dict[UUID, deque[float]] = {}

    def check(self, key_id: UUID, limit: int, now: float | None = None) -> int | None:
        """Record a hit and return None, or return Retry-After seconds when over the limit."""
        now = time.monotonic() if now is None else now
        hits = self._hits.setdefault(key_id, deque())
        while hits and now - hits[0] >= RATE_WINDOW_SECONDS:
            hits.popleft()
        if len(hits) >= limit:
            return max(int(RATE_WINDOW_SECONDS - (now - hits[0])) + 1, 1)
        hits.append(now)
        return None

    def forget(self, key_id: UUID) -> None:
        self._hits.pop(key_id, None)


_limiter = SlidingWindowLimiter()
_usage: dict[UUID, _Usage] = {}
_usage_tasks: set[asyncio.Task] = set()


async def _flush_usage(key_id: UUID, count: int) -> None:
    try:
        async with AsyncSessionLocal() as db:
            await db.execute(
                update(ApiKey)
                .where(ApiKey.id == key_id)
                .values(last_used_at=datetime.now(UTC), request_count=ApiKey.request_count + count)
            )
            await db.commit()
    except Exception as exc:  # noqa: BLE001
        logger.info("[PublicAPI] usage update failed: %s", type(exc).__name__)


def record_usage(key_id: UUID) -> None:
    """Count every request; write last_used_at and the count at most once a minute per key."""
    usage = _usage.setdefault(key_id, _Usage())
    usage.pending += 1
    now = time.monotonic()
    if usage.last_flush and now - usage.last_flush < USAGE_FLUSH_SECONDS:
        return
    count, usage.pending, usage.last_flush = usage.pending, 0, now
    try:
        task = asyncio.get_running_loop().create_task(_flush_usage(key_id, count))
        _usage_tasks.add(task)
        task.add_done_callback(_usage_tasks.discard)
    except RuntimeError:
        usage.pending += count


async def flush_all_usage() -> None:
    """Shutdown: write counts still waiting for their once-a-minute flush."""
    for key_id, usage in list(_usage.items()):
        if usage.pending:
            count, usage.pending = usage.pending, 0
            await _flush_usage(key_id, count)


# ---------------------------------------------------------------- request auth


def token_from_request(request: Request) -> str | None:
    auth = request.headers.get("authorization") or ""
    if auth[:7].lower() == "bearer ":
        return auth[7:].strip() or None
    api_key = (request.headers.get("x-api-key") or "").strip()
    return api_key or None


async def authenticate(request: Request, scope: str | None = None) -> Principal:
    """401 (with WWW-Authenticate: Bearer) for a missing or invalid key, 403 for a
    missing scope, 429 with Retry-After over the per-key rate limit."""
    token = token_from_request(request)
    challenge = {"WWW-Authenticate": 'Bearer realm="proscout"'}
    if not token:
        raise ApiError(401, "unauthorized", "Missing API key. Send Authorization: Bearer psk_...", challenge)
    principal = await verify_key(token)
    if principal is None:
        raise ApiError(401, "unauthorized", "Invalid, revoked or expired API key", {
            "WWW-Authenticate": 'Bearer realm="proscout", error="invalid_token"'
        })
    request.state.key_prefix = principal.prefix
    retry_after = _limiter.check(principal.key_id, rate_limit_per_min())
    if retry_after is not None:
        raise ApiError(
            429, "rate_limited",
            f"Rate limit of {rate_limit_per_min()} requests per minute reached. Retry in {retry_after}s.",
            {"Retry-After": str(retry_after)},
        )
    record_usage(principal.key_id)
    if scope is not None and scope not in principal.scopes:
        raise ApiError(403, "insufficient_scope", f"This key does not have the {scope} scope")
    return principal


def require_scope(scope: str | None):
    """FastAPI dependency. scope=None accepts any valid key."""

    async def dependency(request: Request) -> Principal:
        return await authenticate(request, scope)

    return dependency


def new_request_id() -> str:
    return "req_" + uuid.uuid4().hex[:20]


def key_public(row: ApiKey, campaign_name: str | None = None) -> dict[str, Any]:
    now = datetime.now(UTC)
    if row.revoked_at is not None:
        state = "revoked"
    elif row.expires_at is not None and row.expires_at <= now:
        state = "expired"
    else:
        state = "active"
    return {
        "id": str(row.id),
        "name": row.name,
        "prefix": row.key_prefix,
        "scopes": list(row.scopes or []),
        "default_campaign_id": str(row.default_campaign_id) if row.default_campaign_id else None,
        "default_campaign_name": campaign_name,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "last_used_at": row.last_used_at.isoformat() if row.last_used_at else None,
        "expires_at": row.expires_at.isoformat() if row.expires_at else None,
        "revoked_at": row.revoked_at.isoformat() if row.revoked_at else None,
        "request_count": int(row.request_count or 0),
        "status": state,
    }
