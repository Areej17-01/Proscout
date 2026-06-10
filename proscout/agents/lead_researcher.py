from typing import Any

from proscout.agents.base import BaseAgent
from proscout.core.schemas import A2AMessage


class LeadResearcherAgent(BaseAgent):
    name = "lead_researcher"

    async def handle(self, message: A2AMessage) -> dict[str, Any]:
        return {"status": "enrichment_pending", "lead_profile": message.payload}

