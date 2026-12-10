"""Resend email provider.

Everything Resend-specific lives here so another provider can be added later
without touching the outreach executor. The executor only relies on:
    - send_via_resend(...) -> {"id": ...}
    - EmailProviderError(status_code, message)
    - provider_configured()
"""

import logging
import os
from typing import Any

import httpx

logger = logging.getLogger(__name__)

RESEND_EMAILS_URL = "https://api.resend.com/emails"
RESEND_TIMEOUT_SECONDS = 15.0


class EmailProviderError(Exception):
    """Raised when the provider rejects or fails a send.

    status_code is the provider's HTTP status (None for network errors/timeouts).
    message is the provider's own error text, passed through as-is.
    """

    def __init__(self, status_code: int | None, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message


def resend_api_key() -> str | None:
    value = (os.getenv("RESEND_API_KEY") or "").strip()
    return value or None


def provider_configured() -> bool:
    return resend_api_key() is not None


def _error_message(response: httpx.Response) -> str:
    try:
        data = response.json()
    except ValueError:
        return response.text.strip() or f"Resend returned HTTP {response.status_code}"
    if isinstance(data, dict):
        message = data.get("message") or data.get("error")
        if isinstance(message, str) and message.strip():
            return message.strip()
    return f"Resend returned HTTP {response.status_code}"


async def send_via_resend(
    from_: str,
    to: str,
    subject: str,
    text: str,
    html: str,
    headers: dict[str, str] | None,
    reply_to: str | None,
    idempotency_key: str,
) -> dict[str, Any]:
    api_key = resend_api_key()
    if not api_key:
        raise EmailProviderError(None, "Email provider not configured")

    payload: dict[str, Any] = {
        "from": from_,
        "to": [to],
        "subject": subject,
        "text": text,
        "html": html,
    }
    if headers:
        payload["headers"] = headers
    if reply_to:
        payload["reply_to"] = reply_to

    request_headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "Idempotency-Key": idempotency_key,
    }

    try:
        async with httpx.AsyncClient(timeout=RESEND_TIMEOUT_SECONDS) as client:
            response = await client.post(RESEND_EMAILS_URL, json=payload, headers=request_headers)
    except httpx.TimeoutException as exc:
        raise EmailProviderError(None, "Email provider timed out") from exc
    except httpx.HTTPError as exc:
        raise EmailProviderError(None, f"Email provider request failed: {exc.__class__.__name__}") from exc

    if response.status_code < 200 or response.status_code >= 300:
        raise EmailProviderError(response.status_code, _error_message(response))

    try:
        data = response.json()
    except ValueError as exc:
        raise EmailProviderError(response.status_code, "Resend returned an unreadable response") from exc

    provider_id = data.get("id") if isinstance(data, dict) else None
    if not provider_id:
        raise EmailProviderError(response.status_code, "Resend did not return a message id")
    return {"id": str(provider_id)}
