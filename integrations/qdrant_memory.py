"""The only file that talks to Qdrant (the local option; pinecone_memory.py is the cloud store).

Two ways to run it, chosen in .env (QDRANT_URL wins when both are set):
- QDRANT_PATH: embedded. Qdrant runs inside this process and saves to a folder.
  No Docker, no account. One process at a time can open the folder.
- QDRANT_URL: a server, either local (docker compose up -d qdrant) or Qdrant
  Cloud (also set QDRANT_API_KEY).

Text is turned into vectors on this machine by FastEmbed, so no embedding key is
needed and the text itself is never sent to or stored in Qdrant.

Rules
- Points hold a vector plus the ids/categories in ALLOWED_PAYLOAD. Names,
  companies, email addresses and message text are never put in the payload.
- One collection, partitioned by user_id; every call is filtered by it.
- Blocking work runs in a thread with a 15s timeout.
- Nothing raises. Failures return None (or False), are logged, and are
  readable through last_error().
"""

from __future__ import annotations

import asyncio
import atexit
import logging
import os
import re
import threading
from contextvars import ContextVar
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)

ALLOWED_PAYLOAD = ("user_id", "lead_id", "campaign_id", "kind", "direction", "intent", "occurred_at")
ALLOWED_FILTERS = ("lead_id", "kind", "campaign_id")

REQUEST_TIMEOUT_SECONDS = 15
SETUP_TIMEOUT_SECONDS = 300  # the first run downloads the embedding model
COUNT_TIMEOUT_SECONDS = 4
UPSERT_BATCH = 16  # embedded on this machine's CPU, so kept small enough for the timeout
SCROLL_BATCH = 1000

PROJECT_ROOT = Path(__file__).resolve().parent.parent

_client: Any = None
_embedder: Any = None
_ready = False  # the collection exists and was checked
_healthy: bool | None = None  # None = not tried yet
_setup_lock = threading.RLock()
# The embedded store is not thread safe; a server does not need this.
_embedded_lock = threading.RLock()
# Per task, so parallel background jobs do not read each other's error.
_last_error: ContextVar[str | None] = ContextVar("qdrant_last_error", default=None)


class CollectionMismatch(Exception):
    """A collection with our name exists but does not fit our vectors."""


def _env(name: str, default: str = "") -> str:
    return (os.getenv(name) or "").strip() or default


def backend() -> str | None:
    """server | embedded | None (not configured)."""
    if _env("QDRANT_URL"):
        return "server"
    return "embedded" if _env("QDRANT_PATH") else None


def is_configured() -> bool:
    return backend() is not None


def is_healthy() -> bool:
    """Configured, and the most recent call (if any) worked."""
    return is_configured() and _healthy is not False


def last_error() -> str | None:
    return _last_error.get()


def embed_model() -> str:
    return _env("QDRANT_EMBED_MODEL", "BAAI/bge-small-en-v1.5")


def collection_name() -> str:
    """Vectors of different models cannot be mixed, so each model gets its own collection."""
    model = re.sub(r"[^a-z0-9]+", "-", embed_model().split("/")[-1].lower()).strip("-")
    return f"{_env('QDRANT_COLLECTION', 'proscout-memory')}-{model}"


def _server_url() -> str:
    """"localhost" is tried over IPv6 first, which costs Windows about 2 seconds on every call."""
    return re.sub(r"^((?:https?://)?)localhost(?=[:/]|$)", r"\g<1>127.0.0.1", _env("QDRANT_URL"), flags=re.IGNORECASE)


def _storage_path() -> Path:
    path = Path(_env("QDRANT_PATH")).expanduser()
    return path if path.is_absolute() else PROJECT_ROOT / path


def location() -> str | None:
    """Where the vectors live, safe to show: a host or the configured folder, never credentials."""
    if backend() == "server":
        url = _env("QDRANT_URL")
        return urlsplit(url if "//" in url else f"//{url}").hostname or "unknown host"
    return _env("QDRANT_PATH") or None


def _describe_error(exc: BaseException) -> str:
    if isinstance(exc, TimeoutError):
        return "Qdrant did not answer in time"
    text = " ".join(str(exc).split()) or type(exc).__name__
    if "already accessed by another instance" in text:
        return (
            "The QDRANT_PATH folder is open in another process. Stop it, or run a Qdrant server "
            "(docker compose up -d qdrant) and set QDRANT_URL"
        )
    if type(exc).__name__ == "ResponseHandlingException":  # no connection, DNS or TLS problem
        return f"Cannot connect to Qdrant at {location()}. Is it running, and is QDRANT_URL right?"
    for secret in (_env("QDRANT_API_KEY"), _env("QDRANT_URL")):
        if secret:
            text = text.replace(secret, "[hidden]")
    return text[:300]


def _failed(action: str, exc: BaseException) -> None:
    global _healthy, _ready
    _healthy = False
    _ready = False  # check again next time (the collection may have been deleted)
    _last_error.set(_describe_error(exc))
    logger.warning("[Memory] qdrant %s failed: %s", action, _last_error.get().encode("ascii", "replace").decode())


def _succeeded() -> None:
    global _healthy
    _healthy = True
    _last_error.set(None)


# ------------------------------------------------------------------ blocking work


def _get_client() -> Any:
    global _client
    with _setup_lock:
        if _client is None:
            from qdrant_client import QdrantClient

            if backend() == "server":
                _client = QdrantClient(
                    url=_server_url(),
                    api_key=_env("QDRANT_API_KEY") or None,
                    timeout=REQUEST_TIMEOUT_SECONDS,
                    check_compatibility=False,
                )
            else:
                path = _storage_path()
                path.mkdir(parents=True, exist_ok=True)
                # Calls come from worker threads; _embedded_lock keeps them one at a time.
                _client = QdrantClient(path=str(path), force_disable_check_same_thread=True)
            atexit.register(_client.close)
        return _client


def _get_embedder() -> Any:
    global _embedder
    with _setup_lock:
        if _embedder is None:
            from fastembed import TextEmbedding

            # FastEmbed's own default is the temp folder, which gets cleaned.
            cache = _env("FASTEMBED_CACHE_PATH", str(Path.home() / ".cache" / "fastembed"))
            logger.info("[Memory] loading embedding model %s", embed_model())
            _embedder = TextEmbedding(model_name=embed_model(), cache_dir=cache)
        return _embedder


def _run(method: str, **kwargs: Any) -> Any:
    """One Qdrant call."""
    function = getattr(_get_client(), method)
    if backend() == "server":
        return function(**kwargs)
    with _embedded_lock:
        return function(**kwargs)


def _open(create: bool) -> bool:
    """Check the collection, creating it when allowed. False = it does not exist yet."""
    global _ready
    if _ready:
        return True
    from qdrant_client import models

    with _setup_lock:
        name = collection_name()
        if not _run("collection_exists", collection_name=name):
            if not create:
                return False
            size = _get_embedder().embedding_size
            logger.info("[Memory] creating qdrant collection %s (%s)", name, backend())
            try:
                _run(
                    "create_collection",
                    collection_name=name,
                    vectors_config=models.VectorParams(size=size, distance=models.Distance.COSINE),
                )
            except Exception:
                # Another process may have created it in the meantime.
                if not _run("collection_exists", collection_name=name):
                    raise
        vectors = _run("get_collection", collection_name=name).config.params.vectors
        if getattr(vectors, "size", None) != _get_embedder().embedding_size:
            raise CollectionMismatch(
                f"Collection '{name}' already exists but was not made for Proscout memory. "
                "Set QDRANT_COLLECTION to a new name in .env"
            )
        if create and backend() == "server":  # embedded Qdrant has no payload indexes
            for field in ("user_id", *ALLOWED_FILTERS):
                _run(
                    "create_payload_index",
                    collection_name=name,
                    field_name=field,
                    field_schema=models.KeywordIndexParams(type="keyword", is_tenant=field == "user_id"),
                    wait=True,
                )
        _ready = True
        return True


def _user_filter(user_id: Any, extra: list[Any] | None = None) -> Any:
    from qdrant_client import models

    own = models.FieldCondition(key="user_id", match=models.MatchValue(value=str(user_id)))
    return models.Filter(must=[own, *(extra or [])])


def _payload(user_id: Any, item: dict[str, Any]) -> dict[str, Any]:
    payload = {
        key: item[key] if key == "occurred_at" else str(item[key])
        for key in ALLOWED_PAYLOAD
        if item.get(key) is not None
    }
    payload["user_id"] = str(user_id)
    return payload


def _upsert(user_id: Any, items: list[dict[str, Any]]) -> None:
    from qdrant_client import models

    vectors = _get_embedder().passage_embed([item["text"] for item in items])
    _run(
        "upsert",
        collection_name=collection_name(),
        points=[
            models.PointStruct(id=str(item["id"]), vector=vector.tolist(), payload=_payload(user_id, item))
            for item, vector in zip(items, vectors, strict=True)
        ],
        wait=True,
    )


def _search(user_id: Any, query: str, top_k: int, filters: dict[str, Any]) -> list[dict[str, Any]] | None:
    from qdrant_client import models

    # Never create the collection here; nothing is indexed yet, so the caller uses keywords.
    if not _open(create=False):
        return None
    clauses = [
        models.FieldCondition(key=key, match=models.MatchValue(value=str(value)))
        for key, value in filters.items()
        if key in ALLOWED_FILTERS and value
    ]
    vector = next(iter(_get_embedder().query_embed(query)))
    response = _run(
        "query_points",
        collection_name=collection_name(),
        query=vector.tolist(),
        query_filter=_user_filter(user_id, clauses),
        limit=top_k,
        with_payload=False,
    )
    return [{"id": str(point.id), "score": point.score} for point in response.points]


def _delete(user_id: Any, ids: list[str]) -> None:
    from qdrant_client import models

    if not _open(create=False):
        return
    _run(
        "delete",
        collection_name=collection_name(),
        points_selector=models.FilterSelector(
            filter=_user_filter(user_id, [models.HasIdCondition(has_id=[str(i) for i in ids])])
        ),
        wait=True,
    )


def _count(user_id: Any) -> int:
    if not _run("collection_exists", collection_name=collection_name()):
        return 0
    return _run(
        "count", collection_name=collection_name(), count_filter=_user_filter(user_id), exact=True
    ).count


def _stored_ids(user_id: Any) -> set[str]:
    if not _run("collection_exists", collection_name=collection_name()):
        return set()
    found: set[str] = set()
    offset = None
    while True:
        points, offset = _run(
            "scroll",
            collection_name=collection_name(),
            scroll_filter=_user_filter(user_id),
            limit=SCROLL_BATCH,
            offset=offset,
            with_payload=False,
            with_vectors=False,
        )
        found.update(str(point.id) for point in points)
        if offset is None:
            return found


async def _thread(function: Any, *args: Any, timeout: float = REQUEST_TIMEOUT_SECONDS) -> Any:
    return await asyncio.wait_for(asyncio.to_thread(function, *args), timeout)


# -------------------------------------------------------------------------- public API


async def upsert(user_id: Any, items: list[dict[str, Any]]) -> list[str] | None:
    """Index items ({id, text, ...payload}). Returns the indexed ids, or None if any batch failed."""
    if not is_configured():
        return None
    try:
        if not _ready or _embedder is None:
            await _thread(_open, True, timeout=SETUP_TIMEOUT_SECONDS)
        done: list[str] = []
        for start in range(0, len(items), UPSERT_BATCH):
            batch = items[start:start + UPSERT_BATCH]
            await _thread(_upsert, user_id, batch)
            done.extend(str(item["id"]) for item in batch)
        _succeeded()
        return done
    except Exception as exc:  # noqa: BLE001
        _failed("upsert", exc)
        return None


async def search(
    user_id: Any, query: str, top_k: int, filters: dict[str, Any] | None = None
) -> list[dict[str, Any]] | None:
    """[{id, score}] best first, or None when Qdrant cannot be used (the caller falls back)."""
    if not is_configured():
        return None
    try:
        matches = await _thread(_search, user_id, query, top_k, filters or {})
        _succeeded()
        return matches
    except Exception as exc:  # noqa: BLE001
        _failed("search", exc)
        return None


async def delete(user_id: Any, ids: list[str]) -> bool:
    if not is_configured() or not ids:
        return False
    try:
        await _thread(_delete, user_id, ids)
        _succeeded()
        return True
    except Exception as exc:  # noqa: BLE001
        _failed("delete", exc)
        return False


async def count(user_id: Any) -> int | None:
    """How many of this user's items Qdrant really holds. None = Qdrant cannot be reached."""
    if not is_configured():
        return None
    try:
        # The first call also loads the client library, which can take a few seconds.
        limit = REQUEST_TIMEOUT_SECONDS if _client is None else COUNT_TIMEOUT_SECONDS
        total = await _thread(_count, user_id, timeout=limit)
        _succeeded()
        return total
    except Exception as exc:  # noqa: BLE001
        _failed("count", exc)
        return None


async def stored_ids(user_id: Any) -> set[str] | None:
    """Ids of this user's items in Qdrant. None = Qdrant cannot be reached."""
    if not is_configured():
        return None
    try:
        ids = await _thread(_stored_ids, user_id)
        _succeeded()
        return ids
    except Exception as exc:  # noqa: BLE001
        _failed("id listing", exc)
        return None
