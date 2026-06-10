from typing import Any

from proscout.agents.base import BaseAgent
from proscout.core.schemas import A2AMessage


class PersonaBuilderAgent(BaseAgent):
    name = "persona_builder"

    async def handle(self, message: A2AMessage) -> dict[str, Any]:
        return {"status": "persona_pending", "persona_profile": message.payload}

