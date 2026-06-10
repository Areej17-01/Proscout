from typing import Any


class PatternStore:
    """Local placeholder for PostgreSQL-backed outcome and pattern storage."""

    def __init__(self) -> None:
        self._patterns: list[dict[str, Any]] = []

    async def add_pattern(self, pattern: dict[str, Any]) -> None:
        self._patterns.append(pattern)

    async def list_patterns(self) -> list[dict[str, Any]]:
        return self._patterns.copy()

