from typing import Any

from proscout.integrations.base import IntegrationClient


class ClearbitClient(IntegrationClient):
    def __init__(self, api_key: str | None = None) -> None:
        super().__init__("clearbit", api_key)

    async def enrich_company(self, domain: str) -> dict[str, Any]:
        self.require_configured()
        raise NotImplementedError("Clearbit enrichment is not implemented yet")

