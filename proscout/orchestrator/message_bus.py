from collections import defaultdict
from collections.abc import Awaitable, Callable

from proscout.core.schemas import A2AMessage

MessageHandler = Callable[[A2AMessage], Awaitable[None]]


class MessageBus:
    """In-process A2A bus used until the Redis Pub/Sub adapter is implemented."""

    def __init__(self) -> None:
        self._subscribers: dict[str, list[MessageHandler]] = defaultdict(list)

    def subscribe(self, channel: str, handler: MessageHandler) -> None:
        self._subscribers[channel].append(handler)

    async def publish(self, message: A2AMessage) -> None:
        target = str(message.target_agent or message.event_type)
        for handler in self._subscribers.get(target, []):
            await handler(message)

