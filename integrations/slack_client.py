"""Outbound-only Slack incoming-webhook client.

Safety properties:
- Only https://hooks.slack.com/services/ URLs are ever contacted, so a user
  cannot point the server at an arbitrary address.
- At most one post per SLACK_MIN_INTERVAL seconds per webhook URL.
- A 429 is retried once when Retry-After is short; otherwise it is dropped.
- Never raises. Failures are logged and reported as False / an error string.
- The full webhook URL is a secret and is never logged.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

import httpx

logger = logging.getLogger(__name__)

SLACK_WEBHOOK_PREFIX = "https://hooks.slack.com/services/"
SLACK_TIMEOUT_SECONDS = 5.0
SLACK_MIN_INTERVAL = 1.1
MAX_RETRY_AFTER_SECONDS = 5.0

# Per-webhook throttle state: one lock and the time of the last post.
_locks: dict[str, asyncio.Lock] = {}
_last_post: dict[str, float] = {}


def is_slack_webhook_url(url: str | None) -> bool:
    if not url or not isinstance(url, str):
        return False
    url = url.strip()
    return url.startswith(SLACK_WEBHOOK_PREFIX) and len(url) > len(SLACK_WEBHOOK_PREFIX)


def url_tail(url: str | None) -> str:
    """Last 6 characters, the only part of a webhook URL that is safe to show or log."""
    return (url or "").strip()[-6:]


def mask_webhook(url: str | None) -> str | None:
    if not url:
        return None
    return f"hooks.slack.com/services/...{url_tail(url)}"


def _retry_after_seconds(response: httpx.Response) -> float | None:
    try:
        return float(response.headers.get("Retry-After", ""))
    except ValueError:
        return None


async def _send_once(client: httpx.AsyncClient, url: str, payload: dict[str, Any]) -> httpx.Response:
    return await client.post(url, json=payload)


async def post_to_slack_detailed(
    webhook_url: str, text: str, blocks: list[dict[str, Any]] | None = None
) -> tuple[bool, str | None]:
    """Post a message. Returns (ok, error). Never raises."""
    try:
        if not is_slack_webhook_url(webhook_url):
            logger.info("[Slack] refused a URL that is not a Slack webhook")
            return False, "That is not a Slack webhook URL"

        url = webhook_url.strip()
        tail = url_tail(url)
        payload: dict[str, Any] = {"text": text}
        if blocks:
            payload["blocks"] = blocks

        lock = _locks.setdefault(url, asyncio.Lock())
        async with lock:
            wait = SLACK_MIN_INTERVAL - (time.monotonic() - _last_post.get(url, 0.0))
            if wait > 0:
                await asyncio.sleep(wait)

            async with httpx.AsyncClient(timeout=SLACK_TIMEOUT_SECONDS, follow_redirects=False) as client:
                response = await _send_once(client, url, payload)
                _last_post[url] = time.monotonic()

                if response.status_code == 429:
                    retry_after = _retry_after_seconds(response)
                    if retry_after is not None and 0 <= retry_after <= MAX_RETRY_AFTER_SECONDS:
                        await asyncio.sleep(retry_after)
                        response = await _send_once(client, url, payload)
                        _last_post[url] = time.monotonic()
                    else:
                        logger.info("[Slack] rate limited (Retry-After=%s), dropped post to ...%s",
                                    response.headers.get("Retry-After"), tail)
                        return False, "Slack is rate limiting this webhook, try again later"

            if 200 <= response.status_code < 300:
                return True, None

            # Slack answers with a short code such as invalid_token or no_service.
            reason = (response.text or "").strip()[:80] or f"HTTP {response.status_code}"
            logger.info("[Slack] post to ...%s failed: %s %s", tail, response.status_code, reason)
            return False, f"Slack rejected the message ({response.status_code}: {reason})"
    except httpx.TimeoutException:
        logger.info("[Slack] post to ...%s timed out", url_tail(webhook_url))
        return False, "Slack did not answer in time"
    except Exception as exc:  # never let Slack break the caller
        logger.info("[Slack] post to ...%s failed: %s", url_tail(webhook_url), type(exc).__name__)
        return False, "Could not reach Slack"


async def post_to_slack(webhook_url: str, text: str, blocks: list[dict[str, Any]] | None = None) -> bool:
    ok, _ = await post_to_slack_detailed(webhook_url, text, blocks)
    return ok
