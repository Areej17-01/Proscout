from abc import ABC, abstractmethod
from typing import Any

from proscout.core.schemas import A2AMessage


class BaseAgent(ABC):
    name: str

    def __init__(self, memory: Any | None = None, message_bus: Any | None = None) -> None:
        self.memory = memory
        self.message_bus = message_bus

    async def emit(self, message: A2AMessage) -> None:
        if self.message_bus is not None:
            await self.message_bus.publish(message)

    @abstractmethod
    async def handle(self, message: A2AMessage) -> dict[str, Any]:
        """Handle an A2A message and return a structured result."""

