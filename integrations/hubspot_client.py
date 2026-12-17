"""Thin async client for the HubSpot CRM API (push only).

Auth is a private app / service key token sent as a Bearer header. The token
is a secret: it is never logged and never put into an error message.

Endpoints (checked against developers.hubspot.com, 2026-12-12):
- POST /oauth/v2/private-apps/get/access-token-info  body {"tokenKey": token}
  -> {hubId, userId, appId, scopes}. An unknown token answers 404.
- POST /crm/v3/objects/{type}/search, POST /crm/v3/objects/{type},
  PATCH /crm/v3/objects/{type}/{id}, GET /crm/v3/objects/{type}/{id}
- PUT  /crm/v4/objects/contacts/{id}/associations/default/companies/{id}
- GET  /crm/v3/pipelines/deals
- GET  /account-info/2026-09/details -> {portalId, uiDomain, ...} (v3 kept as fallback)
HubSpot now also documents date-versioned paths (/crm/objects/2026-09/...);
the v3/v4 paths used here remain supported at their previous URLs.
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any

import httpx

logger = logging.getLogger(__name__)

HUBSPOT_API_BASE = "https://api.hubapi.com"
HUBSPOT_TIMEOUT_SECONDS = 10.0
RATE_LIMIT_WAIT_SECONDS = 2.0

# HubSpot-defined association type ids.
ASSOC_DEAL_TO_CONTACT = 3
ASSOC_DEAL_TO_COMPANY = 5  # primary company
ASSOC_NOTE_TO_CONTACT = 202
ASSOC_NOTE_TO_COMPANY = 190
ASSOC_NOTE_TO_DEAL = 214

COMPANY_PROPERTIES = ["name", "domain", "city", "country", "description"]
CONTACT_PROPERTIES = ["email", "firstname", "lastname", "jobtitle", "company"]

_EXISTING_ID_RE = re.compile(r"Existing ID:\s*(\d+)", re.IGNORECASE)


class HubSpotError(Exception):
    def __init__(self, status: int, message: str, category: str | None = None):
        super().__init__(f"{status} {message}")
        self.status = status
        self.message = message
        self.category = category

    @property
    def existing_id(self) -> str | None:
        """For 409 conflicts ("Contact already exists. Existing ID: 123")."""
        match = _EXISTING_ID_RE.search(self.message or "")
        return match.group(1) if match else None


def _assoc(to_id: str, type_id: int) -> dict[str, Any]:
    return {
        "to": {"id": str(to_id)},
        "types": [{"associationCategory": "HUBSPOT_DEFINED", "associationTypeId": type_id}],
    }


class HubSpotClient:
    def __init__(
        self,
        token: str,
        *,
        base_url: str = HUBSPOT_API_BASE,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._token = token
        self._client = httpx.AsyncClient(
            base_url=base_url,
            timeout=HUBSPOT_TIMEOUT_SECONDS,
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            follow_redirects=False,
            transport=transport,
        )

    async def __aenter__(self) -> "HubSpotClient":
        return self

    async def __aexit__(self, *exc_info: Any) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._client.aclose()

    # ------------------------------------------------------------ transport

    def _scrub(self, text: str) -> str:
        return text.replace(self._token, "[token]") if self._token else text

    async def _request(self, method: str, path: str, *, json: Any = None, auth: bool = True) -> Any:
        for attempt in (1, 2):
            try:
                request = self._client.build_request(method, path, json=json)
                if not auth:
                    request.headers.pop("Authorization", None)  # token travels in the body instead
                response = await self._client.send(request)
            except httpx.HTTPError as exc:
                raise HubSpotError(0, f"network error ({type(exc).__name__})", "NETWORK") from None
            if response.status_code == 429 and attempt == 1:
                logger.info("[HubSpot] rate limited, retrying in %ss", RATE_LIMIT_WAIT_SECONDS)
                await asyncio.sleep(RATE_LIMIT_WAIT_SECONDS)
                continue
            if 200 <= response.status_code < 300:
                if response.status_code == 204 or not response.content:
                    return {}
                try:
                    return response.json()
                except ValueError:
                    return {}
            raise self._error(response)
        raise HubSpotError(429, "rate limited", "RATE_LIMIT")  # pragma: no cover

    def _error(self, response: httpx.Response) -> HubSpotError:
        message, category = "", None
        try:
            body = response.json()
            if isinstance(body, dict):
                message = str(body.get("message") or "")
                # 429 bodies use errorType; other errors use category.
                category = body.get("category") or body.get("errorType")
        except ValueError:
            pass
        if not message:
            message = response.reason_phrase or "request failed"
        return HubSpotError(response.status_code, self._scrub(message)[:500], category)

    # ------------------------------------------------------------ account

    async def token_info(self) -> dict[str, Any]:
        """Returns {"hub_id": str, "scopes": [...]}."""
        data = await self._request(
            "POST",
            "/oauth/v2/private-apps/get/access-token-info",
            json={"tokenKey": self._token},
            auth=False,
        )
        hub_id = data.get("hubId")
        return {
            "hub_id": str(hub_id) if hub_id is not None else None,
            "scopes": list(data.get("scopes") or []),
        }

    async def account_details(self) -> dict[str, Any]:
        """Hub id and UI domain for any valid token, including service keys.

        Service keys are not known to the private-app token endpoint and HubSpot
        documents no way to read their scopes, so scopes come back as None.
        """
        try:
            data = await self._request("GET", "/account-info/2026-09/details")
        except HubSpotError as exc:
            if exc.status != 404:
                raise
            data = await self._request("GET", "/account-info/v3/details")
        portal_id = data.get("portalId")
        return {
            "hub_id": str(portal_id) if portal_id is not None else None,
            "scopes": None,
            "ui_domain": data.get("uiDomain") or None,
        }

    # ------------------------------------------------------------ helpers

    async def _search_one(self, object_type: str, prop: str, value: str, properties: list[str]) -> dict | None:
        data = await self._request(
            "POST",
            f"/crm/v3/objects/{object_type}/search",
            json={
                "filterGroups": [{"filters": [{"propertyName": prop, "operator": "EQ", "value": value}]}],
                "properties": properties,
                "limit": 1,
            },
        )
        results = data.get("results") or []
        return results[0] if results else None

    async def _get(self, object_type: str, object_id: str, properties: list[str]) -> dict | None:
        try:
            return await self._request(
                "GET", f"/crm/v3/objects/{object_type}/{object_id}?properties={','.join(properties)}"
            )
        except HubSpotError as exc:
            if exc.status == 404:
                return None
            raise

    async def _create(self, object_type: str, props: dict, associations: list | None = None) -> dict:
        body: dict[str, Any] = {"properties": props}
        if associations:
            body["associations"] = associations
        return await self._request("POST", f"/crm/v3/objects/{object_type}", json=body)

    async def _update(self, object_type: str, object_id: str, props: dict) -> dict:
        return await self._request("PATCH", f"/crm/v3/objects/{object_type}/{object_id}", json={"properties": props})

    # ------------------------------------------------------------ companies

    async def find_company(self, domain: str | None = None, name: str | None = None) -> dict | None:
        if domain:
            return await self._search_one("companies", "domain", domain, COMPANY_PROPERTIES)
        if name:
            return await self._search_one("companies", "name", name, COMPANY_PROPERTIES)
        return None

    async def get_company(self, company_id: str) -> dict | None:
        return await self._get("companies", company_id, COMPANY_PROPERTIES)

    async def create_company(self, props: dict) -> dict:
        return await self._create("companies", props)

    async def update_company(self, company_id: str, props: dict) -> dict:
        return await self._update("companies", company_id, props)

    # ------------------------------------------------------------ contacts

    async def find_contact(self, email: str) -> dict | None:
        return await self._search_one("contacts", "email", email, CONTACT_PROPERTIES)

    async def get_contact(self, contact_id: str) -> dict | None:
        return await self._get("contacts", contact_id, CONTACT_PROPERTIES)

    async def create_contact(self, props: dict) -> dict:
        return await self._create("contacts", props)

    async def update_contact(self, contact_id: str, props: dict) -> dict:
        return await self._update("contacts", contact_id, props)

    async def associate_contact_company(self, contact_id: str, company_id: str) -> None:
        await self._request(
            "PUT", f"/crm/v4/objects/contacts/{contact_id}/associations/default/companies/{company_id}"
        )

    # ------------------------------------------------------------ deals

    async def get_deal_pipelines(self) -> list[dict]:
        data = await self._request("GET", "/crm/v3/pipelines/deals")
        return list(data.get("results") or [])

    async def create_deal(self, props: dict, contact_id: str | None, company_id: str | None) -> dict:
        associations = []
        if contact_id:
            associations.append(_assoc(contact_id, ASSOC_DEAL_TO_CONTACT))
        if company_id:
            associations.append(_assoc(company_id, ASSOC_DEAL_TO_COMPANY))
        return await self._create("deals", props, associations)

    async def update_deal(self, deal_id: str, props: dict) -> dict:
        return await self._update("deals", deal_id, props)

    # ------------------------------------------------------------ notes

    async def create_note(
        self,
        html_body: str,
        timestamp: str,
        contact_id: str | None = None,
        company_id: str | None = None,
        deal_id: str | None = None,
    ) -> dict:
        associations = []
        if contact_id:
            associations.append(_assoc(contact_id, ASSOC_NOTE_TO_CONTACT))
        if company_id:
            associations.append(_assoc(company_id, ASSOC_NOTE_TO_COMPANY))
        if deal_id:
            associations.append(_assoc(deal_id, ASSOC_NOTE_TO_DEAL))
        return await self._create("notes", {"hs_timestamp": timestamp, "hs_note_body": html_body}, associations)
