import pytest

from proscout.agents.message_writer import MessageWriterAgent
from proscout.core.schemas import A2AMessage


@pytest.mark.asyncio
async def test_message_writer_returns_three_variants() -> None:
    agent = MessageWriterAgent()
    result = await agent.handle(
        A2AMessage(
            source_agent="test",
            target_agent="message_writer",
            event_type="message.write",
            payload={"channel": "email"},
        )
    )

    assert result["status"] == "drafted"
    assert len(result["message_variants"]["variants"]) == 3

