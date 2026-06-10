from datetime import UTC, datetime, timedelta
from typing import Any


class EntityCache:
    """Small in-memory cache with TTL semantics for local development."""

    def __init__(self) -> None:
        self._values: dict[str, tuple[Any, datetime | None]] = {}

    async def get(self, key: str) -> Any | None:
        record = self._values.get(key)
        if record is None:
            return None
        value, expires_at = record
        if expires_at is not None and expires_at <= datetime.now(UTC):
            self._values.pop(key, None)
            return None
        return value

    async def set(self, key: str, value: Any, ttl_seconds: int | None = None) -> None:
        expires_at = (
            datetime.now(UTC) + timedelta(seconds=ttl_seconds) if ttl_seconds is not None else None
        )
        self._values[key] = (value, expires_at)

    async def delete(self, key: str) -> None:
        self._values.pop(key, None)

