"""The only file that talks to Pinecone (the cloud store; qdrant_memory.py is the local option).

API used: the document-index API of the Pinecone SDK v10.1+/v11
(pc.indexes.create(schema=...) with an `embed` config on a string field, then
index.documents.upsert / search / delete). Pinecone embeds the text itself on
write and on search, so no embedding key is needed. The older
create_index_for_model / upsert_records calls are "legacy integrated indexes"
and are not used.

Rules
- Only the text and the ids/categories in ALLOWED_METADATA are ever sent.
  Names, companies and email addresses are never put in metadata.
- One namespace per user; every call is scoped to it.
- The SDK is synchronous: calls run in a thread with a 15s timeout.
- Nothing raises. Failures return None (or False), are logged, and are
  readable through last_error().
"""

from __future__ import annotations

import asyncio
import logging
import os
from contextvars import ContextVar
from typing import Any

logger = logging.getLogger(__name__)

TEXT_FIELD = "text"
ALLOWED_METADATA = ("user_id", "lead_id", "campaign_id", "kind", "direction", "intent", "occurred_at")
ALLOWED_FILTERS = ("lead_id", "kind", "campaign_id")

REQUEST_TIMEOUT_SECONDS = 15
CREATE_TIMEOUT_SECONDS = 120
UPSERT_BATCH = 90  # Pinecone allows 96 documents per request when it embeds the text
DELETE_BATCH = 1000

_client: Any = None
_index: Any = None
_lock: asyncio.Lock | None = None
_healthy: bool | None = None  # None = not tried yet
# Per task, so parallel background jobs do not read each other's error.
_last_error: ContextVar[str | None] = ContextVar("pinecone_last_error", default=None)


class IndexMismatch(Exception):
    """An index with our name exists but was not created by Proscout."""


def _env(name: str, default: str = "") -> str:
    return (os.getenv(name) or "").strip() or default


def backend() -> str:
    return "cloud"


def location() -> str:
    return f"{cloud()} {region()}"


def collection_name() -> str:
    return index_name()


def index_name() -> str:
    return _env("PINECONE_INDEX_NAME", "proscout-memory")


def region() -> str:
    return _env("PINECONE_REGION", "us-east-1")


def cloud() -> str:
    return _env("PINECONE_CLOUD", "aws")


def embed_model() -> str:
    return _env("PINECONE_EMBED_MODEL", "llama-text-embed-v2")


def is_configured() -> bool:
    return bool(_env("PINECONE_API_KEY"))


def is_healthy() -> bool:
    """Configured, and the most recent call (if any) worked."""
    return is_configured() and _healthy is not False


def last_error() -> str | None:
    return _last_error.get()


def namespace(user_id: Any) -> str:
    return f"u_{user_id}"


def _describe_error(exc: BaseException) -> str:
    if isinstance(exc, TimeoutError):
        return "Pinecone did not answer in time"
    text = " ".join(str(exc).split()) or type(exc).__name__
    key = _env("PINECONE_API_KEY")
    if key:
        text = text.replace(key, "[key hidden]")
    return text[:300]


def _failed(action: str, exc: BaseException) -> None:
    global _healthy, _index
    _healthy = False
    _index = None  # reconnect next time (the index may have been deleted or recreated)
    _last_error.set(_describe_error(exc))
    logger.warning("[Memory] pinecone %s failed: %s", action, _last_error.get())


def _succeeded() -> None:
    global _healthy
    _healthy = True
    _last_error.set(None)


# ------------------------------------------------------------------ blocking SDK calls


def _get_client() -> Any:
    global _client
    if _client is None:
        from pinecone import Pinecone, RetryConfig

        # The service layer does its own retries.
        _client = Pinecone(
            api_key=_env("PINECONE_API_KEY"),
            timeout=REQUEST_TIMEOUT_SECONDS,
            retry_config=RetryConfig(max_retries=0),
        )
    return _client


def _open_index(create: bool) -> Any | None:
    """Connect to the index, creating it when allowed. None = it does not exist yet."""
    from pinecone import ConflictError, NotFoundError

    client, name = _get_client(), index_name()
    try:
        model = client.indexes.describe(name)
    except NotFoundError:
        if not create:
            return None
        logger.info("[Memory] creating pinecone index %s (%s %s, %s)", name, cloud(), region(), embed_model())
        try:
            model = client.indexes.create(
                name=name,
                schema={"fields": {TEXT_FIELD: {"type": "string", "embed": {"model": embed_model()}}}},
                deployment={"deployment_type": "managed", "cloud": cloud(), "region": region()},
                timeout=CREATE_TIMEOUT_SECONDS,
            )
        except ConflictError:  # created by another process in the meantime
            model = client.indexes.describe(name)
    field = (getattr(model.schema, "fields", None) or {}).get(TEXT_FIELD)
    if getattr(field, "embed", None) is None:
        raise IndexMismatch(
            f"Index '{name}' already exists but was not made for Proscout memory. "
            "Set PINECONE_INDEX_NAME to a new name in .env"
        )
    if not model.status.ready:
        raise TimeoutError
    return client.index(host=model.host)


async def _ensure(create: bool) -> Any | None:
    global _index, _lock
    if _index is not None:
        return _index
    if _lock is None:
        _lock = asyncio.Lock()
    async with _lock:
        if _index is None:
            limit = CREATE_TIMEOUT_SECONDS + 2 * REQUEST_TIMEOUT_SECONDS if create else REQUEST_TIMEOUT_SECONDS
            _index = await asyncio.wait_for(asyncio.to_thread(_open_index, create), limit)
        return _index


async def _call(function: Any, **kwargs: Any) -> Any:
    return await asyncio.wait_for(asyncio.to_thread(function, **kwargs), REQUEST_TIMEOUT_SECONDS)


# -------------------------------------------------------------------------- public API


async def ensure_index() -> bool:
    """Connect to the index and create it if it is missing. Cached after the first success."""
    if not is_configured():
        return False
    try:
        await _ensure(create=True)
        _succeeded()
        return True
    except Exception as exc:  # noqa: BLE001
        _failed("index setup", exc)
        return False


def _document(user_id: Any, item: dict[str, Any]) -> dict[str, Any]:
    document = {"_id": str(item["id"]), TEXT_FIELD: item["text"]}
    for key in ALLOWED_METADATA:
        value = item.get(key)
        if value is not None:
            document[key] = value if key == "occurred_at" else str(value)
    document["user_id"] = str(user_id)
    return document


async def upsert(user_id: Any, items: list[dict[str, Any]]) -> list[str] | None:
    """Index items ({id, text, ...metadata}). Returns the indexed ids, or None if any batch failed."""
    if not is_configured():
        return None
    try:
        index = await _ensure(create=True)
        done: list[str] = []
        for start in range(0, len(items), UPSERT_BATCH):
            batch = items[start:start + UPSERT_BATCH]
            await _call(
                index.documents.upsert,
                namespace=namespace(user_id),
                documents=[_document(user_id, item) for item in batch],
            )
            done.extend(str(item["id"]) for item in batch)
        _succeeded()
        return done
    except Exception as exc:  # noqa: BLE001
        _failed("upsert", exc)
        return None


async def search(
    user_id: Any, query: str, top_k: int, filters: dict[str, Any] | None = None
) -> list[dict[str, Any]] | None:
    """[{id, score}] best first, or None when Pinecone cannot be used (the caller falls back)."""
    if not is_configured():
        return None
    try:
        # Never create the index here: a search must not wait minutes for it.
        index = await _ensure(create=False)
        if index is None:
            return None
        clauses = {
            key: {"$eq": str(value)} for key, value in (filters or {}).items() if key in ALLOWED_FILTERS and value
        }
        response = await _call(
            index.documents.search,
            namespace=namespace(user_id),
            top_k=top_k,
            score_by=[{"type": "embed", "fields": [TEXT_FIELD], "query": query}],
            filter=clauses or None,
        )
        _succeeded()
        return [{"id": match.id, "score": match.score} for match in response.matches]
    except Exception as exc:  # noqa: BLE001
        _failed("search", exc)
        return None


async def delete(user_id: Any, ids: list[str]) -> bool:
    if not is_configured() or not ids:
        return False
    from pinecone import NotFoundError

    try:
        index = await _ensure(create=False)
        if index is None:
            return True
        for start in range(0, len(ids), DELETE_BATCH):
            try:
                await _call(
                    index.documents.delete,
                    namespace=namespace(user_id),
                    ids=[str(i) for i in ids[start:start + DELETE_BATCH]],
                )
            except NotFoundError:  # nothing was ever indexed for this user
                break
        _succeeded()
        return True
    except Exception as exc:  # noqa: BLE001
        _failed("delete", exc)
        return False


# count() and stored_ids() only support the status card and "Index existing messages".
# If they fail, search may still work, so they do not mark Pinecone as unhealthy.


def _count(index: Any, user_id: Any) -> int:
    from pinecone import NotFoundError

    try:
        return int(index.describe_namespace(name=namespace(user_id)).record_count)
    except NotFoundError:  # nothing was ever indexed for this user
        return 0


def _list_ids(index: Any, user_id: Any) -> set[str]:
    from pinecone import NotFoundError

    try:
        return {str(document.id) for document in index.documents.list(namespace=namespace(user_id))}
    except NotFoundError:
        return set()


async def count(user_id: Any) -> int | None:
    """How many of this user's items Pinecone holds (it can lag by a few seconds). None = unknown."""
    if not is_configured():
        return None
    try:
        index = await _ensure(create=False)
        return 0 if index is None else await _call(_count, index=index, user_id=user_id)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[Memory] pinecone count failed: %s", _describe_error(exc))
        return None


async def stored_ids(user_id: Any) -> set[str] | None:
    """Ids of this user's items in Pinecone. None = unknown."""
    if not is_configured():
        return None
    try:
        index = await _ensure(create=False)
        return set() if index is None else await _call(_list_ids, index=index, user_id=user_id)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[Memory] pinecone id listing failed: %s", _describe_error(exc))
        return None
