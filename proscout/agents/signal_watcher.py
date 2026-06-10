from typing import Any

from proscout.agents.base import BaseAgent
from proscout.core.schemas import A2AMessage


class SignalWatcherAgent(BaseAgent):
    name = "signal_watcher"

    async def handle(self, message: A2AMessage) -> dict[str, Any]:
        return {"status": "queued", "signal": message.payload}

