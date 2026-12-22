"""Async client for the Notion API. Reads pages; create_page() is the only call that writes.

Auth is an internal integration token sent as a Bearer header. The token is a
secret: it is never logged and never put into an error message.

Checked against developers.notion.com (2026-12-13):
- Notion-Version is required on every request. NOTION_API_VERSION defaults to
  2026-03-11; the code also works with 2026-12-01 (the current latest).
- GET /users/me: the bot's name is the top-level "name"; the workspace name is
  bot.workspace_name.
- POST /search filter value is "page" (or "data_source"); results may include
  data_source objects, which are skipped.
- Since 2026-03-11 "archived" is replaced by "in_trash"; both are checked.
- 429 rate_limited and 529 service_overload carry Retry-After in seconds.

Checked 2026-12-17 for create_page():
- Needs the Insert content capability; without it Notion answers 403.
- At most 100 blocks per request (more are appended with PATCH /blocks/{id}/children)
  and 2000 characters per rich text object.
- Creating is not idempotent, so only 429 and 529 are retried, as for every call here.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import time
from typing import Any

import httpx

logger = logging.getLogger(__name__)

NOTION_API_BASE = "https://api.notion.com/v1"
DEFAULT_NOTION_API_VERSION = "2026-03-11"
NOTION_TIMEOUT_SECONDS = 15.0
MIN_INTERVAL_SECONDS = 1 / 3  # at most 3 requests per second per token
MAX_RETRY_AFTER_SECONDS = 20.0
MAX_RETRIES = 2
RETRY_STATUSES = (429, 529)
MAX_BLOCKS_PER_REQUEST = 100

# Per-token throttle state, keyed by a hash so the token itself is not kept as a key.
_throttle_locks: dict[str, asyncio.Lock] = {}
_last_request: dict[str, float] = {}


def notion_api_version() -> str:
    return (os.getenv("NOTION_API_VERSION") or DEFAULT_NOTION_API_VERSION).strip()


class NotionError(Exception):
    def __init__(self, status: int, code: str | None, message: str):
        super().__init__(f"{status} {code}: {message}")
        self.status = status
        self.code = code
        self.message = message


def _retry_after(response: httpx.Response) -> float:
    try:
        seconds = float(response.headers.get("Retry-After", "1"))
    except ValueError:
        seconds = 1.0
    return max(0.0, min(seconds, MAX_RETRY_AFTER_SECONDS))


def _is_trashed(item: dict) -> bool:
    return bool(item.get("in_trash") or item.get("archived"))


class NotionClient:
    def __init__(self, token: str, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._token = token
        self._key = hashlib.sha256(token.encode()).hexdigest()[:16]
        self._client = httpx.AsyncClient(
            base_url=NOTION_API_BASE,
            timeout=NOTION_TIMEOUT_SECONDS,
            headers={
                "Authorization": f"Bearer {token}",
                "Notion-Version": notion_api_version(),
                "Content-Type": "application/json",
            },
            follow_redirects=False,
            transport=transport,
        )

    async def __aenter__(self) -> "NotionClient":
        return self

    async def __aexit__(self, *exc_info: Any) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._client.aclose()

    # ------------------------------------------------------------ transport

    async def _throttle(self) -> None:
        lock = _throttle_locks.setdefault(self._key, asyncio.Lock())
        async with lock:
            wait = _last_request.get(self._key, 0.0) + MIN_INTERVAL_SECONDS - time.monotonic()
            if wait > 0:
                await asyncio.sleep(wait)
            _last_request[self._key] = time.monotonic()

    def _scrub(self, text: str) -> str:
        return text.replace(self._token, "[token]") if self._token else text

    async def _request(self, method: str, path: str, *, json: Any = None, params: dict | None = None) -> dict:
        for attempt in range(MAX_RETRIES + 1):
            await self._throttle()
            try:
                response = await self._client.request(method, path, json=json, params=params)
            except httpx.HTTPError as exc:
                raise NotionError(0, "network_error", f"could not reach Notion ({type(exc).__name__})") from None
            if response.status_code in RETRY_STATUSES and attempt < MAX_RETRIES:
                wait = _retry_after(response)
                logger.info("[Notion] busy (%s), retrying in %.1fs", response.status_code, wait)
                await asyncio.sleep(wait)
                continue
            if 200 <= response.status_code < 300:
                try:
                    data = response.json()
                except ValueError:
                    data = {}
                return data if isinstance(data, dict) else {}
            raise self._error(response)
        raise NotionError(429, "rate_limited", "Notion is busy; try again shortly")  # pragma: no cover

    def _error(self, response: httpx.Response) -> NotionError:
        code, message = None, ""
        try:
            body = response.json()
            if isinstance(body, dict):
                code = body.get("code")
                message = str(body.get("message") or "")
        except ValueError:
            pass
        return NotionError(response.status_code, code, self._scrub(message or response.reason_phrase or "request failed")[:500])

    # ------------------------------------------------------------ endpoints

    async def me(self) -> dict[str, Any]:
        data = await self._request("GET", "/users/me")
        bot = data.get("bot") if isinstance(data.get("bot"), dict) else {}
        return {
            "bot_name": data.get("name") or None,
            "workspace_name": bot.get("workspace_name") or None,
        }

    async def search_pages(self, query: str | None = None, cursor: str | None = None) -> dict[str, Any]:
        body: dict[str, Any] = {
            "filter": {"property": "object", "value": "page"},
            "sort": {"direction": "descending", "timestamp": "last_edited_time"},
            "page_size": 25,
        }
        if query:
            body["query"] = query
        if cursor:
            body["start_cursor"] = cursor
        data = await self._request("POST", "/search", json=body)
        pages = [
            item for item in (data.get("results") or [])
            if isinstance(item, dict) and item.get("object") == "page" and not _is_trashed(item)
        ]
        return {"results": pages, "next_cursor": data.get("next_cursor") if data.get("has_more") else None}

    async def get_page(self, page_id: str) -> dict[str, Any]:
        return await self._request("GET", f"/pages/{page_id}")

    async def get_block_children(self, block_id: str, cursor: str | None = None) -> dict[str, Any]:
        params: dict[str, Any] = {"page_size": 100}
        if cursor:
            params["start_cursor"] = cursor
        return await self._request("GET", f"/blocks/{block_id}/children", params=params)

    async def create_page(self, parent_page_id: str, title: str, blocks: list[dict[str, Any]]) -> dict[str, Any]:
        """Create a child page. Blocks beyond the first 100 are appended in further requests."""
        page = await self._request(
            "POST",
            "/pages",
            json={
                "parent": {"type": "page_id", "page_id": parent_page_id},
                "properties": {"title": {"title": [{"type": "text", "text": {"content": title[:2000]}}]}},
                "children": blocks[:MAX_BLOCKS_PER_REQUEST],
            },
        )
        for start in range(MAX_BLOCKS_PER_REQUEST, len(blocks), MAX_BLOCKS_PER_REQUEST):
            chunk = blocks[start : start + MAX_BLOCKS_PER_REQUEST]
            await self._request("PATCH", f"/blocks/{page['id']}/children", json={"children": chunk})
        return page

    @staticmethod
    def page_title(page: dict[str, Any]) -> str:
        for prop in (page.get("properties") or {}).values():
            if isinstance(prop, dict) and prop.get("type") == "title":
                return "".join(part.get("plain_text", "") for part in prop.get("title") or []).strip()
        return ""

    @staticmethod
    def is_trashed(item: dict[str, Any]) -> bool:
        return _is_trashed(item)
