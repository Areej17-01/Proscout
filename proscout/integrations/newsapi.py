from typing import Any

from proscout.integrations.base import IntegrationClient


class NewsAPIClient(IntegrationClient):
    def __init__(self, api_key: str | None = None) -> None:
        super().__init__("newsapi", api_key)

    async def search_company_news(self, company: str) -> list[dict[str, Any]]:
        self.require_configured()
        raise NotImplementedError("NewsAPI search is not implemented yet")

