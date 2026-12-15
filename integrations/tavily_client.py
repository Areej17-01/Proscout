"""Minimal Tavily Search client for the Signal Watcher.

Checked against docs.tavily.com (search endpoint, Dec 2026):
- POST https://api.tavily.com/search with "Authorization: Bearer <key>".
- search_depth "basic" costs 1 credit ("advanced" costs 2). It is always sent
  explicitly, and auto_parameters is never sent (it may switch to advanced).
- published_date is only returned when include_published_date is true. It is
  automatic for topic "news"; for "general" it must be requested (beta flag).
  The format is RFC 2822 ("Tue, 11 Mar 2025 17:00:00 GMT") and may be null.
- time_range accepts day|week|month|year (or d|w|m|y). max_results is 0-20.
- Errors: 401 bad key, 429 rate limit (Retry-After), 432 plan credit limit,
  433 pay-as-you-go limit, 5xx server errors.

The API key is never logged.
"""

import asyncio
import logging
import os
from typing import Any

import httpx

logger = logging.getLogger(__name__)

TAVILY_SEARCH_URL = "https://api.tavily.com/search"
TIMEOUT_SECONDS = 15.0
RETRY_DELAY_SECONDS = 2.0
ALLOWED_TOPICS = {"general", "news"}
ALLOWED_TIME_RANGES = {"day", "week", "month", "year"}


class TavilyError(RuntimeError):
    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


def tavily_configured() -> bool:
    return bool((os.getenv("TAVILY_API_KEY") or "").strip())


def _scrub(text: str, key: str) -> str:
    return text.replace(key, "***") if key else text


def _payload(query: str, topic: str, time_range: str | None, include_domains: list[str] | None,
             max_results: int) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "query": query,
        "topic": topic if topic in ALLOWED_TOPICS else "general",
        "search_depth": "basic",
        "max_results": max(1, min(int(max_results), 20)),
        "include_answer": False,
        "include_raw_content": False,
        "include_images": False,
    }
    if time_range in ALLOWED_TIME_RANGES:
        payload["time_range"] = time_range
    if include_domains:
        payload["include_domains"] = list(include_domains)
    if payload["topic"] != "news":
        # Automatic for news; must be asked for explicitly on general.
        payload["include_published_date"] = True
    return payload


def _clean(item: dict[str, Any]) -> dict[str, Any] | None:
    url = str(item.get("url") or "").strip()
    if not url.lower().startswith(("http://", "https://")):
        return None
    return {
        "title": str(item.get("title") or "").strip(),
        "url": url,
        "content": str(item.get("content") or "").strip(),
        "published_date": (str(item["published_date"]).strip() or None) if item.get("published_date") else None,
    }


async def tavily_search(
    query: str,
    topic: str = "general",
    time_range: str | None = None,
    include_domains: list[str] | None = None,
    max_results: int = 8,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> list[dict[str, Any]]:
    """Return [{title, url, content, published_date|None}]. Raises TavilyError."""
    key = (os.getenv("TAVILY_API_KEY") or "").strip()
    if not key:
        raise TavilyError("Add TAVILY_API_KEY to .env", status=400)
    payload = _payload(query, topic, time_range, include_domains, max_results)
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}

    async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS, transport=transport) as client:
        for attempt in (1, 2):
            try:
                response = await client.post(TAVILY_SEARCH_URL, json=payload, headers=headers)
            except httpx.HTTPError as exc:
                if attempt == 1:
                    await asyncio.sleep(RETRY_DELAY_SECONDS)
                    continue
                raise TavilyError(f"Tavily request failed: {_scrub(type(exc).__name__, key)}") from None

            status = response.status_code
            if status in (401, 403):
                raise TavilyError(f"Tavily rejected TAVILY_API_KEY (HTTP {status})", status=status)
            if status in (432, 433):
                raise TavilyError(f"Tavily credit limit reached on your plan (HTTP {status})", status=status)
            if (status == 429 or status >= 500) and attempt == 1:
                logger.warning("[Tavily] HTTP %s, retrying once in %.0fs", status, RETRY_DELAY_SECONDS)
                await asyncio.sleep(RETRY_DELAY_SECONDS)
                continue
            if status >= 400:
                raise TavilyError(f"Tavily search failed (HTTP {status})", status=status)
            try:
                data = response.json()
            except ValueError:
                raise TavilyError("Tavily returned an unreadable response", status=status) from None
            results = data.get("results") if isinstance(data, dict) else None
            return [r for r in (_clean(i) for i in (results or []) if isinstance(i, dict)) if r]
    raise TavilyError("Tavily search failed")
