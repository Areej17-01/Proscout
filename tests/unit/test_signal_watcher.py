import pytest

from proscout.agents.signal_watcher import SignalWatcherAgent
from proscout.core.schemas import A2AMessage


@pytest.mark.asyncio
async def test_signal_watcher_accepts_signal_payload() -> None:
    agent = SignalWatcherAgent()
    result = await agent.handle(
        A2AMessage(
            source_agent="test",
            target_agent="signal_watcher",
            event_type="signal.detected",
            payload={"company": "ExampleCo"},
        )
    )

    assert result["status"] == "queued"
    assert result["signal"]["company"] == "ExampleCo"

