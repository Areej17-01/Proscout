from typing import Any


class ConversationMemoryStore:
    """Local placeholder for the future Pinecone-backed conversation memory."""

    def __init__(self) -> None:
        self._events: list[dict[str, Any]] = []

    async def add_event(self, event: dict[str, Any]) -> None:
        self._events.append(event)

    async def search(self, lead_id: str, limit: int = 10) -> list[dict[str, Any]]:
        matches = [event for event in self._events if event.get("lead_id") == lead_id]
        return matches[-limit:]

