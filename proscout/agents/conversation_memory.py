from typing import Any

from proscout.agents.base import BaseAgent
from proscout.core.schemas import A2AMessage


class ConversationMemoryAgent(BaseAgent):
    name = "conversation_memory"

    async def handle(self, message: A2AMessage) -> dict[str, Any]:
        if self.memory is None:
            return {"status": "memory_not_configured", "event": message.payload}
        await self.memory.remember_conversation_event(message.payload)
        return {"status": "stored"}

