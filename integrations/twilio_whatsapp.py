"""Twilio WhatsApp REST client and webhook signature check (Feature 22).

No Twilio SDK: httpx with HTTP basic auth (Account SID : Auth Token).
Never logs the auth token, phone numbers or message bodies.

Checked against Twilio's docs:
- Send: POST /2010-04-01/Accounts/{sid}/Messages.json, form fields To, From,
  Body, StatusCallback; WhatsApp addresses are "whatsapp:+E164". A direct
  (no Messaging Service) send starts as status "queued".
- Fetch account: GET /2010-04-01/Accounts/{sid}.json -> friendly_name, status
  (active | suspended | closed).
- Signature: base64(HMAC-SHA1(auth token, url + every POST param sorted by
  name (case-sensitive) with name and value appended, no delimiters)). The url
  is the exact URL Twilio requested, query string included and port KEPT (for
  messaging webhooks Twilio does not drop :443 or :80). All received params are
  used, never a fixed list, because Twilio adds new ones without notice.
"""

import base64
import hashlib
import hmac
from typing import Any

import httpx

API_BASE = "https://api.twilio.com/2010-04-01"
TIMEOUT = 15.0
SANDBOX_SENDER = "whatsapp:+14155238886"

FRIENDLY_ERRORS = {
    63016: "Window closed: WhatsApp requires an approved template, which Proscout does not support yet",
    63015: (
        "This number has not joined your sandbox, or joined more than 3 days ago. "
        "Send the join code from the phone again"
    ),
    63003: "This number is not on WhatsApp",
    21211: "That phone number is not valid",
    # Twilio titles 20003 "Permission Denied": bad credentials or a suspended/closed account.
    20003: "Twilio rejected your credentials",
}


class TwilioError(Exception):
    def __init__(self, status: int, code: int | None, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


def friendly_error(code: Any, message: str | None = None) -> str:
    try:
        number = int(code) if code not in (None, "") else None
    except (TypeError, ValueError):
        number = None
    if number in FRIENDLY_ERRORS:
        return FRIENDLY_ERRORS[number]
    text = " ".join(str(message or "").split())[:300]
    if text:
        return text
    return f"Twilio error {number}" if number else "Twilio could not send this message"


def whatsapp_address(e164: str) -> str:
    return e164 if e164.startswith("whatsapp:") else f"whatsapp:{e164}"


class Client:
    def __init__(self, account_sid: str, auth_token: str) -> None:
        self.account_sid = account_sid
        self._auth = (account_sid, auth_token)

    async def _request(self, method: str, path: str, data: dict[str, str] | None = None) -> dict[str, Any]:
        try:
            async with httpx.AsyncClient(timeout=TIMEOUT, auth=self._auth) as http:
                response = await http.request(method, f"{API_BASE}{path}", data=data)
        except httpx.HTTPError as exc:
            raise TwilioError(0, None, f"Could not reach Twilio ({type(exc).__name__})") from None
        try:
            payload = response.json()
        except ValueError:
            payload = {}
        if response.status_code >= 400:
            payload = payload if isinstance(payload, dict) else {}
            code = payload.get("code")
            raise TwilioError(
                response.status_code,
                int(code) if isinstance(code, int) or str(code).isdigit() else None,
                str(payload.get("message") or f"HTTP {response.status_code}"),
            )
        return payload if isinstance(payload, dict) else {}

    async def verify(self) -> dict[str, Any]:
        account = await self._request("GET", f"/Accounts/{self.account_sid}.json")
        return {"friendly_name": account.get("friendly_name"), "status": account.get("status"), "type": account.get("type")}

    async def send_text(self, from_: str, to: str, body: str, status_callback: str | None) -> dict[str, Any]:
        data = {"From": whatsapp_address(from_), "To": whatsapp_address(to), "Body": body}
        if status_callback:
            data["StatusCallback"] = status_callback
        result = await self._request("POST", f"/Accounts/{self.account_sid}/Messages.json", data)
        if not result.get("sid"):
            raise TwilioError(502, None, "Twilio returned no message id")
        return {"sid": result["sid"], "status": result.get("status")}


def compute_signature(auth_token: str, url: str, params: list[tuple[str, str]]) -> str:
    """Twilio's request signature for a form-encoded POST.

    Twilio's docs do not say how repeated names are ordered; like Twilio's own
    libraries, values of one name are sorted too."""
    data = url + "".join(name + value for name, value in sorted(params, key=lambda kv: (kv[0], kv[1])))
    digest = hmac.new(auth_token.encode("utf-8"), data.encode("utf-8"), hashlib.sha1).digest()
    return base64.b64encode(digest).decode("ascii")


def validate_signature(auth_token: str, url: str, params: list[tuple[str, str]] | dict[str, str], header: str | None) -> bool:
    if not auth_token or not header:
        return False
    pairs = list(params.items()) if isinstance(params, dict) else list(params)
    expected = compute_signature(auth_token, url, pairs)
    return hmac.compare_digest(expected.encode("ascii"), header.strip().encode("ascii", "ignore"))
