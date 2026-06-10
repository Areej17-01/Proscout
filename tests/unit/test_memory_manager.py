import pytest


@pytest.mark.asyncio
async def test_memory_manager_stores_conversation_event(memory_manager) -> None:
    await memory_manager.remember_conversation_event(
        {"lead_id": "lead_1", "channel": "email", "text": "hello"}
    )

    context = await memory_manager.conversation_context("lead_1")

    assert len(context) == 1
    assert context[0]["text"] == "hello"

