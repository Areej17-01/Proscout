from typing import Any

from proscout.memory.cache import EntityCache
from proscout.memory.conversations import ConversationMemoryStore
from proscout.memory.patterns import PatternStore


class MemoryManager:
    def __init__(
        self,
        cache: EntityCache | None = None,
        conversations: ConversationMemoryStore | None = None,
        patterns: PatternStore | None = None,
    ) -> None:
        self.cache = cache or EntityCache()
        self.conversations = conversations or ConversationMemoryStore()
        self.patterns = patterns or PatternStore()

    async def get_cached_profile(self, key: str) -> Any | None:
        return await self.cache.get(key)

    async def cache_profile(self, key: str, profile: dict[str, Any], ttl_seconds: int) -> None:
        await self.cache.set(key, profile, ttl_seconds)

    async def remember_conversation_event(self, event: dict[str, Any]) -> None:
        await self.conversations.add_event(event)

    async def conversation_context(self, lead_id: str, limit: int = 10) -> list[dict[str, Any]]:
        return await self.conversations.search(lead_id, limit)

    async def record_pattern(self, pattern: dict[str, Any]) -> None:
        await self.patterns.add_pattern(pattern)

