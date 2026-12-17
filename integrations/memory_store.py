"""Chooses the vector store behind conversation memory: Pinecone (cloud) or Qdrant (local or cloud).

MEMORY_STORE=pinecone | qdrant picks one. Blank chooses automatically: Pinecone
when PINECONE_API_KEY is set, otherwise Qdrant when QDRANT_URL or QDRANT_PATH is
set, otherwise none (keyword search).

Both adapters have the same functions, so callers only use this module:
is_configured, is_healthy, last_error, upsert, search, delete, count, stored_ids.
"""

from __future__ import annotations

import os
from types import ModuleType
from typing import Any

from integrations import pinecone_memory, qdrant_memory

STORES: dict[str, ModuleType] = {"pinecone": pinecone_memory, "qdrant": qdrant_memory}


def _active() -> tuple[str | None, ModuleType | None]:
    choice = (os.getenv("MEMORY_STORE") or "").strip().lower()
    if choice in STORES:
        return choice, STORES[choice]
    for name, module in STORES.items():
        if module.is_configured():
            return name, module
    return None, None


def name() -> str | None:
    """pinecone | qdrant | None."""
    return _active()[0]


def is_configured() -> bool:
    module = _active()[1]
    return module is not None and module.is_configured()


def is_healthy() -> bool:
    module = _active()[1]
    return module is not None and module.is_healthy()


def last_error() -> str | None:
    module = _active()[1]
    return module.last_error() if module else None


def describe() -> dict[str, Any]:
    """Where memory is indexed, safe to show (no keys)."""
    store, module = _active()
    if module is None or not module.is_configured():
        return {"store": store, "backend": None, "location": None, "collection": None, "embed_model": None}
    return {
        "store": store,
        "backend": module.backend(),
        "location": module.location(),
        "collection": module.collection_name(),
        "embed_model": module.embed_model(),
    }


async def upsert(user_id: Any, items: list[dict[str, Any]]) -> list[str] | None:
    module = _active()[1]
    return await module.upsert(user_id, items) if module else None


async def search(
    user_id: Any, query: str, top_k: int, filters: dict[str, Any] | None = None
) -> list[dict[str, Any]] | None:
    module = _active()[1]
    return await module.search(user_id, query, top_k, filters) if module else None


async def delete(user_id: Any, ids: list[str]) -> bool:
    """Deletes from every configured store, so nothing stays behind in one used earlier."""
    results = [await module.delete(user_id, ids) for module in STORES.values() if module.is_configured()]
    return bool(results) and all(results)


async def count(user_id: Any) -> int | None:
    module = _active()[1]
    return await module.count(user_id) if module else None


async def stored_ids(user_id: Any) -> set[str] | None:
    module = _active()[1]
    return await module.stored_ids(user_id) if module else None
