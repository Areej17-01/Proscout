from typing import Any

from proscout.integrations.base import IntegrationClient


class BuiltWithClient(IntegrationClient):
    def __init__(self, api_key: str | None = None) -> None:
        super().__init__("builtwith", api_key)

    async def detect_stack(self, domain: str) -> dict[str, Any]:
        self.require_configured()
        raise NotImplementedError("BuiltWith stack detection is not implemented yet")

