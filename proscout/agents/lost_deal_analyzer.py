from typing import Any

from proscout.agents.base import BaseAgent
from proscout.core.schemas import A2AMessage


class LostDealAnalyzerAgent(BaseAgent):
    name = "lost_deal_analyzer"

    async def handle(self, message: A2AMessage) -> dict[str, Any]:
        return {"status": "analysis_pending", "loss_context": message.payload}

