from typing import Any

from proscout.integrations.base import IntegrationClient


class CalendlyClient(IntegrationClient):
    def __init__(self, api_key: str | None = None) -> None:
        super().__init__("calendly", api_key)

    async def parse_booking_event(self, payload: dict[str, Any]) -> dict[str, Any]:
        self.require_configured()
        return payload

