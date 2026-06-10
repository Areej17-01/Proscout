from typing import Any

from proscout.agents.base import BaseAgent
from proscout.core.schemas import A2AMessage


class CRMLoggerAgent(BaseAgent):
    name = "crm_logger"

    async def handle(self, message: A2AMessage) -> dict[str, Any]:
        return {"status": "crm_log_pending", "activity": message.payload}

