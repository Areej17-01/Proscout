"""Public Resend webhook endpoint: POST /webhooks/resend (no Clerk auth).

Requests are authenticated with Svix signatures, verified by hand (hmac,
hashlib, base64), per Resend's and Svix's docs:
  signed content = f"{svix_id}.{svix_timestamp}.{raw_body}"
  key            = base64-decode(secret without the "whsec_" prefix)
  signature      = base64(HMAC-SHA256(key, signed content))
  svix-signature = space-separated "v1,<base64>" entries; any v1 may match.
Timestamps more than 5 minutes from now are rejected (replay protection).

Never logs the secret or the payload: only the type, svix-id and match result.
"""

import base64
import binascii
import hashlib
import hmac
import json
import logging
import os
import time
from datetime import UTC, datetime

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from services.email_events import process_resend_event

logger = logging.getLogger(__name__)

router = APIRouter(tags=["webhooks"], include_in_schema=False)

TOLERANCE_SECONDS = 5 * 60

# Last rejection, for the Settings status line. Holds a short reason only.
last_rejection: dict[str, object] = {"reason": None, "at": None}


class SignatureError(Exception):
    pass


def webhook_secret() -> str | None:
    return (os.getenv("RESEND_WEBHOOK_SECRET") or "").strip() or None


def secret_key(secret: str) -> bytes:
    raw = secret[len("whsec_"):] if secret.startswith("whsec_") else secret
    try:
        return base64.b64decode(raw, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise SignatureError("secret is not valid base64") from exc


def verify_signature(secret: str, svix_id: str, svix_timestamp: str, body: bytes, header: str, now: float | None = None) -> None:
    try:
        sent_at = int(svix_timestamp)
    except ValueError as exc:
        raise SignatureError("bad timestamp") from exc
    if abs((now if now is not None else time.time()) - sent_at) > TOLERANCE_SECONDS:
        raise SignatureError("timestamp outside tolerance")
    signed = f"{svix_id}.{svix_timestamp}.".encode() + body
    expected = base64.b64encode(hmac.new(secret_key(secret), signed, hashlib.sha256).digest()).decode()
    for entry in header.split():
        version, _, signature = entry.partition(",")
        if version == "v1" and hmac.compare_digest(signature.encode(), expected.encode()):
            return
    raise SignatureError("signature mismatch")


def reject(status: int, reason: str, detail: str) -> JSONResponse:
    last_rejection["reason"] = reason
    last_rejection["at"] = datetime.now(UTC)
    logger.info("[Webhook] rejected: %s", reason)
    return JSONResponse(status_code=status, content={"detail": detail})


@router.post("/webhooks/resend")
async def resend_webhook(request: Request) -> JSONResponse:
    body = await request.body()  # raw bytes: never re-serialize before verifying
    svix_id = request.headers.get("svix-id")
    svix_timestamp = request.headers.get("svix-timestamp")
    svix_signature = request.headers.get("svix-signature")
    if not (svix_id and svix_timestamp and svix_signature):
        return reject(400, "missing svix headers", "Missing svix-id, svix-timestamp or svix-signature header")

    secret = webhook_secret()
    if not secret:
        logger.info("[Webhook] rejected: secret not configured")
        return JSONResponse(status_code=503, content={"detail": "Webhook secret not configured"})

    try:
        verify_signature(secret, svix_id, svix_timestamp, body, svix_signature)
    except SignatureError as exc:
        if str(exc) == "secret is not valid base64":
            return reject(503, str(exc), "Webhook secret is not valid")
        return reject(401, str(exc), "Invalid signature")

    try:
        event = json.loads(body)
        if not isinstance(event, dict):
            raise ValueError("payload is not an object")
    except ValueError:
        return reject(400, "invalid JSON", "Invalid JSON")

    try:
        result = await process_resend_event(event, svix_id)
    except Exception as exc:  # Resend retries on non-2xx
        logger.warning("[Webhook] resend type=%s id=%s failed: %s", event.get("type"), svix_id, type(exc).__name__)
        return JSONResponse(status_code=500, content={"detail": "Could not process event"})

    logger.info(
        "[Webhook] resend type=%s id=%s matched=%s%s",
        event.get("type"),
        svix_id,
        result.get("matched"),
        " duplicate=True" if result.get("duplicate") else "",
    )
    return JSONResponse(status_code=200, content={"ok": True})
