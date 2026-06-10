from typing import Any

from proscout.agents.base import BaseAgent
from proscout.core.schemas import A2AMessage
from proscout.orchestrator.scheduler import DEFAULT_FOLLOWUP_SEQUENCE


class FollowupSchedulerAgent(BaseAgent):
    name = "followup_scheduler"

    async def handle(self, message: A2AMessage) -> dict[str, Any]:
        return {
            "status": "scheduled",
            "sequence": [step.model_dump(mode="json") for step in DEFAULT_FOLLOWUP_SEQUENCE],
            "context": message.payload,
        }

