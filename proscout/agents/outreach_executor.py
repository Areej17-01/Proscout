from typing import Any
from uuid import uuid4

from proscout.agents.base import BaseAgent
from proscout.core.schemas import A2AMessage, Channel, SendReceipt


class OutreachExecutorAgent(BaseAgent):
    name = "outreach_executor"

    async def handle(self, message: A2AMessage) -> dict[str, Any]:
        receipt = SendReceipt(
            message_id=f"msg_{uuid4().hex}",
            channel=Channel(message.payload.get("channel", Channel.email)),
            lead_id=message.payload.get("lead_id", "unknown"),
            campaign_id=message.payload.get("campaign_id", "default"),
        )
        return {"status": "send_pending", "receipt": receipt.model_dump(mode="json")}

