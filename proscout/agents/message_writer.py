from typing import Any

from proscout.agents.base import BaseAgent
from proscout.core.schemas import A2AMessage, Channel, MessageVariant, MessageVariants


class MessageWriterAgent(BaseAgent):
    name = "message_writer"

    async def handle(self, message: A2AMessage) -> dict[str, Any]:
        channel = Channel(message.payload.get("channel", Channel.email))
        variants = MessageVariants(
            channel=channel,
            variants=[
                MessageVariant(label="direct", body="Direct outreach draft placeholder."),
                MessageVariant(label="question", body="Question-led outreach draft placeholder."),
                MessageVariant(label="value", body="Value-led outreach draft placeholder."),
            ],
            subject_lines=["Quick idea", "Noticed a signal"],
            recommended_variant="value",
        )
        return {"status": "drafted", "message_variants": variants.model_dump(mode="json")}

