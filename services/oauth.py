"""One-click "Connect" (OAuth 2.0 authorization code flow) for Slack, HubSpot and Notion.

Flow
  1. POST /api/v1/oauth/{provider}/start (Clerk auth, from the console) returns a URL on
     APP_BASE_URL with a one-time ticket that lives 60 seconds.
  2. The browser opens /api/v1/oauth/{provider}/begin?ticket=... That sets a short-lived
     HttpOnly cookie holding a random nonce and redirects to the provider's sign-in page,
     with a signed `state` that carries the user id, provider, nonce and expiry.
  3. The provider sends the browser back to /api/v1/oauth/{provider}/callback. We check
     the state signature, the expiry, that the nonce matches the cookie (so the flow
     finishes in the same browser that started it) and that the nonce is unused. Then the
     code is exchanged for tokens and saved where the paste-a-token flow saves them.

Docs checked (2026-12-23):
  Slack   https://docs.slack.dev/authentication/installing-with-oauth (redirect must be HTTPS)
  HubSpot https://developers.hubspot.com/docs/api-reference/latest/authentication/manage-oauth-tokens
  Notion  https://developers.notion.com/docs/authorization

Secrets: client secrets, codes and tokens are never logged or returned.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import os
import secrets
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode
from uuid import UUID

import httpx

logger = logging.getLogger(__name__)

STATE_TTL_SECONDS = 600
TICKET_TTL_SECONDS = 60
COOKIE_NAME = "ps_oauth_nonce"
COOKIE_PATH = "/api/v1/oauth"
HTTP_TIMEOUT = 15.0
HUBSPOT_REFRESH_MARGIN = timedelta(minutes=2)

# HubSpot: the dated token endpoint replaces /oauth/v1 (deprecated on 2027-02-16).
# Override with HUBSPOT_OAUTH_TOKEN_URL if HubSpot moves it again.
HUBSPOT_TOKEN_URL_DEFAULT = "https://api.hubapi.com/oauth/2026-03/token"
HUBSPOT_TOKEN_URL_LEGACY = "https://api.hubapi.com/oauth/v1/token"


class OAuthError(Exception):
    """A problem to show the user. `message` is safe to display (no secrets)."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


@dataclass(frozen=True)
class Provider:
    key: str
    label: str
    env_prefix: str
    authorize_url: str
    https_only: bool
    console_url: str  # where you register the app
    help: str

    @property
    def client_id(self) -> str:
        return (os.getenv(f"{self.env_prefix}_CLIENT_ID") or "").strip()

    @property
    def client_secret(self) -> str:
        return (os.getenv(f"{self.env_prefix}_CLIENT_SECRET") or "").strip()

    @property
    def configured(self) -> bool:
        return bool(self.client_id and self.client_secret)


PROVIDERS: dict[str, Provider] = {
    "slack": Provider(
        key="slack",
        label="Slack",
        env_prefix="SLACK",
        authorize_url="https://slack.com/oauth/v2/authorize",
        https_only=True,
        console_url="https://api.slack.com/apps",
        help="Create a Slack app, add the incoming-webhook scope and this redirect URL under OAuth & Permissions.",
    ),
    "hubspot": Provider(
        key="hubspot",
        label="HubSpot",
        env_prefix="HUBSPOT",
        authorize_url="https://app.hubspot.com/oauth/authorize",
        https_only=False,  # http://localhost is accepted for development
        console_url="https://developers.hubspot.com/",
        help="Create a HubSpot app with OAuth, add the CRM scopes Proscout needs and this redirect URL.",
    ),
    "notion": Provider(
        key="notion",
        label="Notion",
        env_prefix="NOTION",
        authorize_url="https://api.notion.com/v1/oauth/authorize",
        https_only=False,
        console_url="https://www.notion.so/profile/integrations",
        help="Create a public Notion integration and add this redirect URL.",
    ),
}


# ------------------------------------------------------------------ URLs


def base_url() -> str:
    return (os.getenv("APP_BASE_URL") or "http://localhost:8000").strip().rstrip("/")


def redirect_uri(provider: str) -> str:
    return f"{base_url()}/api/v1/oauth/{provider}/callback"


def console_url(params: dict[str, str] | None = None) -> str:
    query = f"?{urlencode(params)}" if params else ""
    return f"{base_url()}/app/console.html{query}"


def is_https(url: str) -> bool:
    return url.lower().startswith("https://")


def provider_status(key: str) -> dict[str, Any]:
    p = PROVIDERS[key]
    uri = redirect_uri(key)
    problem = None
    if not p.configured:
        problem = f"Add {p.env_prefix}_CLIENT_ID and {p.env_prefix}_CLIENT_SECRET to .env, then restart."
    elif p.https_only and not is_https(uri):
        problem = f"{p.label} only accepts an https address. Set APP_BASE_URL to your https URL (a deployment or a tunnel)."
    return {
        "provider": key,
        "label": p.label,
        "configured": p.configured,
        "ready": problem is None,
        "problem": problem,
        "redirect_uri": uri,
        "setup_url": p.console_url,
        "setup_help": p.help,
    }


def get_provider(key: str) -> Provider:
    p = PROVIDERS.get(key)
    if p is None:
        raise OAuthError("Unknown provider")
    return p


# ------------------------------------------------------------------ signing


_process_secret = secrets.token_bytes(32)


def _secret() -> bytes:
    """OAUTH_STATE_SECRET, else UNSUBSCRIBE_SECRET, else a per-process random key.
    A random key is fine for one server process: a flow only has to live 10 minutes."""
    value = (os.getenv("OAUTH_STATE_SECRET") or os.getenv("UNSUBSCRIBE_SECRET") or "").strip()
    return hashlib.sha256(b"proscout-oauth:" + value.encode()).digest() if value else _process_secret


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def sign(payload: dict[str, Any]) -> str:
    body = _b64(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode())
    mac = _b64(hmac.new(_secret(), body.encode(), hashlib.sha256).digest())
    return f"{body}.{mac}"


def unsign(token: str, *, kind: str, now: float | None = None) -> dict[str, Any]:
    """The payload of a token we signed, or OAuthError. Checks signature, kind and expiry."""
    try:
        body, mac = (token or "").split(".", 1)
        expected = _b64(hmac.new(_secret(), body.encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(expected, mac):
            raise ValueError("bad signature")
        payload = json.loads(_unb64(body))
    except (ValueError, json.JSONDecodeError, UnicodeDecodeError):
        raise OAuthError("This sign-in link is not valid. Start again from Settings.") from None
    if payload.get("k") != kind:
        raise OAuthError("This sign-in link is not valid. Start again from Settings.")
    if float(payload.get("e") or 0) < (now if now is not None else time.time()):
        raise OAuthError("The sign-in took too long. Start again from Settings.")
    return payload


class _UsedNonces:
    """Single use for tickets and states, kept in memory until they expire anyway."""

    def __init__(self) -> None:
        self._seen: dict[str, float] = {}

    def use(self, nonce: str, expires: float) -> bool:
        now = time.time()
        self._seen = {n: e for n, e in self._seen.items() if e > now}
        if nonce in self._seen:
            return False
        self._seen[nonce] = expires
        return True


_used = _UsedNonces()


def make_ticket(user_id: UUID | str, provider: str, now: float | None = None) -> str:
    t = now if now is not None else time.time()
    return sign({"k": "ticket", "u": str(user_id), "p": provider, "n": secrets.token_urlsafe(16), "e": t + TICKET_TTL_SECONDS})


def redeem_ticket(ticket: str, provider: str) -> str:
    """User id from a ticket. One use only."""
    payload = unsign(ticket, kind="ticket")
    if payload.get("p") != provider or not _used.use("t:" + payload["n"], float(payload["e"])):
        raise OAuthError("This sign-in link was already used. Start again from Settings.")
    return payload["u"]


def make_state(user_id: str, provider: str, now: float | None = None) -> tuple[str, str]:
    """(state, nonce). The nonce also goes into the browser cookie."""
    t = now if now is not None else time.time()
    nonce = secrets.token_urlsafe(24)
    return sign({"k": "state", "u": str(user_id), "p": provider, "n": nonce, "e": t + STATE_TTL_SECONDS}), nonce


def check_state(state: str, provider: str, cookie_nonce: str | None) -> str:
    """User id from a callback state. Same browser (cookie), same provider, one use."""
    payload = unsign(state, kind="state")
    if payload.get("p") != provider:
        raise OAuthError("This sign-in link is not valid. Start again from Settings.")
    if not cookie_nonce or not hmac.compare_digest(str(cookie_nonce), str(payload.get("n"))):
        raise OAuthError("Finish connecting in the same browser you started in. Start again from Settings.")
    if not _used.use("s:" + payload["n"], float(payload["e"])):
        raise OAuthError("This sign-in was already completed.")
    return payload["u"]


# ------------------------------------------------------------------ authorize


def scopes_for(provider: str) -> list[str]:
    if provider == "slack":
        return ["incoming-webhook"]
    if provider == "hubspot":
        from services.crm_sync import REQUIRED_SCOPES

        return list(REQUIRED_SCOPES)
    return []


def authorize_url(provider: str, state: str) -> str:
    p = get_provider(provider)
    params: dict[str, str] = {"client_id": p.client_id, "redirect_uri": redirect_uri(provider), "state": state}
    if provider == "slack":
        params["scope"] = ",".join(scopes_for("slack"))
    elif provider == "hubspot":
        params["scope"] = " ".join(scopes_for("hubspot"))
    elif provider == "notion":
        params["response_type"] = "code"
        params["owner"] = "user"
    return f"{p.authorize_url}?{urlencode(params)}"


# ------------------------------------------------------------------ token exchange


def _basic(p: Provider) -> str:
    return "Basic " + base64.b64encode(f"{p.client_id}:{p.client_secret}".encode()).decode()


async def _post(url: str, *, transport: httpx.AsyncBaseTransport | None = None, **kwargs: Any) -> httpx.Response:
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT, transport=transport) as client:
        return await client.post(url, **kwargs)


async def exchange_slack(code: str, transport: httpx.AsyncBaseTransport | None = None) -> dict[str, Any]:
    p = PROVIDERS["slack"]
    try:
        resp = await _post(
            "https://slack.com/api/oauth.v2.access",
            transport=transport,
            data={"code": code, "redirect_uri": redirect_uri("slack")},
            headers={"Authorization": _basic(p)},
        )
        data = resp.json()
    except (httpx.HTTPError, ValueError):
        raise OAuthError("Could not reach Slack. Try again.") from None
    if not data.get("ok"):
        logger.info("[OAuth] provider=slack exchange failed error=%s", data.get("error"))
        raise OAuthError(f"Slack did not accept the sign-in ({data.get('error') or 'unknown error'}).")
    hook = data.get("incoming_webhook") or {}
    if not hook.get("url"):
        raise OAuthError("Slack did not return a channel. Pick a channel on the Slack screen and try again.")
    return {
        "webhook_url": hook["url"],
        "channel": hook.get("channel"),
        "team_name": (data.get("team") or {}).get("name"),
        "access_token": data.get("access_token"),
    }


async def _hubspot_token_request(form: dict[str, str], transport: httpx.AsyncBaseTransport | None = None) -> dict[str, Any]:
    p = PROVIDERS["hubspot"]
    form = {**form, "client_id": p.client_id, "client_secret": p.client_secret}
    url = (os.getenv("HUBSPOT_OAUTH_TOKEN_URL") or HUBSPOT_TOKEN_URL_DEFAULT).strip()
    try:
        resp = await _post(url, transport=transport, data=form)
        if resp.status_code == 404 and url != HUBSPOT_TOKEN_URL_LEGACY:
            resp = await _post(HUBSPOT_TOKEN_URL_LEGACY, transport=transport, data=form)
        data = resp.json()
    except (httpx.HTTPError, ValueError):
        raise OAuthError("Could not reach HubSpot. Try again.") from None
    if resp.status_code >= 400 or not data.get("access_token"):
        logger.info("[OAuth] provider=hubspot token request failed status=%s", resp.status_code)
        raise OAuthError(data.get("message") or "HubSpot did not accept the sign-in.")
    return data


async def exchange_hubspot(code: str, transport: httpx.AsyncBaseTransport | None = None) -> dict[str, Any]:
    data = await _hubspot_token_request(
        {"grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri("hubspot")}, transport
    )
    return _hubspot_tokens(data)


def _hubspot_tokens(data: dict[str, Any], previous_refresh: str | None = None) -> dict[str, Any]:
    expires_in = int(data.get("expires_in") or 1800)
    return {
        "access_token": data["access_token"],
        "refresh_token": data.get("refresh_token") or previous_refresh,
        "expires_at": (datetime.now(UTC) + timedelta(seconds=expires_in)).isoformat(),
        "scopes": data.get("scopes"),
        "hub_id": str(data["hub_id"]) if data.get("hub_id") else None,
    }


async def exchange_notion(code: str, transport: httpx.AsyncBaseTransport | None = None) -> dict[str, Any]:
    p = PROVIDERS["notion"]
    try:
        resp = await _post(
            "https://api.notion.com/v1/oauth/token",
            transport=transport,
            json={"grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri("notion")},
            headers={
                "Authorization": _basic(p),
                "Notion-Version": (os.getenv("NOTION_API_VERSION") or "2026-03-11").strip(),
            },
        )
        data = resp.json()
    except (httpx.HTTPError, ValueError):
        raise OAuthError("Could not reach Notion. Try again.") from None
    if resp.status_code >= 400 or not data.get("access_token"):
        logger.info("[OAuth] provider=notion exchange failed status=%s code=%s", resp.status_code, data.get("code") or data.get("error"))
        raise OAuthError("Notion did not accept the sign-in.")
    return {
        "access_token": data["access_token"],
        "refresh_token": data.get("refresh_token"),
        "workspace_name": data.get("workspace_name"),
        "workspace_id": data.get("workspace_id"),
        "bot_id": data.get("bot_id"),
    }


# ------------------------------------------------------------------ HubSpot refresh


_hubspot_locks: dict[str, asyncio.Lock] = {}


def needs_refresh(config: dict[str, Any], now: datetime | None = None) -> bool:
    if config.get("auth") != "oauth" or not config.get("refresh_token"):
        return False
    try:
        expires = datetime.fromisoformat(str(config.get("expires_at")))
    except ValueError:
        return True
    return expires - HUBSPOT_REFRESH_MARGIN <= (now or datetime.now(UTC))


async def hubspot_access_token(user_id: UUID | str) -> str | None:
    """A usable HubSpot token for this user: a pasted token as is, an OAuth token refreshed
    when it is about to expire (HubSpot access tokens last 30 minutes)."""
    from sqlalchemy import select

    from database.connection import AsyncSessionLocal
    from database.models import UserIntegration

    uid = UUID(str(user_id))
    lock = _hubspot_locks.setdefault(str(uid), asyncio.Lock())
    async with lock:
        async with AsyncSessionLocal() as db:
            row = await db.scalar(
                select(UserIntegration).where(UserIntegration.user_id == uid, UserIntegration.provider == "hubspot")
            )
            if row is None or not row.enabled:
                return None
            config = dict(row.config or {})
            if not needs_refresh(config):
                return config.get("access_token")
            data = await _hubspot_token_request({"grant_type": "refresh_token", "refresh_token": config["refresh_token"]})
            fresh = _hubspot_tokens(data, previous_refresh=config.get("refresh_token"))
            config.update({k: fresh[k] for k in ("access_token", "refresh_token", "expires_at")})
            row.config = config
            row.updated_at = datetime.now(UTC)
            await db.commit()
            logger.info("[OAuth] provider=hubspot refreshed user=%s", uid)
            return config["access_token"]


# ------------------------------------------------------------------ revoke (best effort)


async def revoke(provider: str, config: dict[str, Any]) -> None:
    """Tell the provider we are done. Never raises: disconnecting always succeeds locally."""
    if config.get("auth") != "oauth":
        return
    try:
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
            if provider == "slack" and config.get("access_token"):
                await client.post("https://slack.com/api/auth.revoke", headers={"Authorization": f"Bearer {config['access_token']}"})
            elif provider == "hubspot" and config.get("refresh_token"):
                await client.delete(f"https://api.hubapi.com/oauth/v1/refresh-tokens/{config['refresh_token']}")
            # Notion documents no revoke endpoint; people remove access in Notion's settings.
        logger.info("[OAuth] provider=%s revoked", provider)
    except httpx.HTTPError:
        logger.info("[OAuth] provider=%s revoke failed (ignored)", provider)
