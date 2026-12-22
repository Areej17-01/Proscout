"""Public Twilio WhatsApp webhooks (Feature 22). No Clerk auth: X-Twilio-Signature instead.

POST /webhooks/twilio/whatsapp          inbound messages  -> 200 "<Response></Response>" (text/xml)
POST /webhooks/twilio/whatsapp/status   status callbacks  -> 200

The user is found by the AccountSid in the payload; the signature is checked
with that user's auth token. The URL signed is APP_BASE_URL + the request
path (+ query string), because behind a tunnel the app does not see the public
URL Twilio called. Every received form field is included in the signature.
Missing or invalid signature -> 403. Unexpected error -> 500 (Twilio retries).
Never logs the token, phone numbers or message bodies.
"""

import logging
import os
from typing import Any
from urllib.parse import parse_qsl

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response
from sqlalchemy import select

from database.connection import AsyncSessionLocal
from database.models import UserIntegration
from integrations.twilio_whatsapp import validate_signature
from services.whatsapp_events import handle_inbound, handle_status
from services.whatsapp_service import PROVIDER

logger = logging.getLogger(__name__)

router = APIRouter(tags=["webhooks"], include_in_schema=False)

EMPTY_TWIML = "<Response></Response>"


def signed_url(request: Request) -> str:
    base = (os.getenv("APP_BASE_URL") or "").strip().rstrip("/")
    if not base:
        return str(request.url)
    query = request.url.query
    return f"{base}{request.url.path}" + (f"?{query}" if query else "")


async def _parse(request: Request) -> list[tuple[str, str]]:
    raw = await request.body()
    return parse_qsl(raw.decode("utf-8", "replace"), keep_blank_values=True)


async def _authenticate(request: Request, pairs: list[tuple[str, str]]) -> Any:
    """The user_id whose Twilio token signed this request, or None."""
    header = request.headers.get("X-Twilio-Signature")
    account_sid = next((value for name, value in pairs if name == "AccountSid"), "").strip()
    if not header or not account_sid:
        return None
    async with AsyncSessionLocal() as db:
        rows = (
            await db.scalars(
                select(UserIntegration).where(
                    UserIntegration.provider == PROVIDER,
                    UserIntegration.enabled.is_(True),
                    UserIntegration.config["account_sid"].as_string() == account_sid,
                )
            )
        ).all()
    url = signed_url(request)
    for row in rows:
        token = (row.config or {}).get("auth_token") or ""
        if validate_signature(token, url, pairs, header):
            return row.user_id
    return None


def _forbidden(reason: str) -> JSONResponse:
    logger.info("[WhatsApp] webhook rejected: %s", reason)
    return JSONResponse(status_code=403, content={"detail": "Invalid Twilio signature"})


@router.post("/webhooks/twilio/whatsapp")
async def twilio_inbound(request: Request) -> Response:
    try:
        pairs = await _parse(request)
        user_id = await _authenticate(request, pairs)
        if user_id is None:
            return _forbidden("missing or invalid signature")
        await handle_inbound(user_id, dict(pairs))
    except Exception as exc:  # noqa: BLE001
        logger.warning("[WhatsApp] inbound webhook failed: %s", type(exc).__name__)
        return JSONResponse(status_code=500, content={"detail": "Could not process message"})
    return Response(content=EMPTY_TWIML, media_type="text/xml", status_code=200)


@router.post("/webhooks/twilio/whatsapp/status")
async def twilio_status(request: Request) -> Response:
    try:
        pairs = await _parse(request)
        user_id = await _authenticate(request, pairs)
        if user_id is None:
            return _forbidden("missing or invalid signature")
        await handle_status(user_id, dict(pairs))
    except Exception as exc:  # noqa: BLE001
        logger.warning("[WhatsApp] status webhook failed: %s", type(exc).__name__)
        return JSONResponse(status_code=500, content={"detail": "Could not process status"})
    return Response(status_code=200)
