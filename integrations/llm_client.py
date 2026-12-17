"""The only file that calls an AI model.

Providers: OpenRouter, OpenAI, Gemini, and Ollama for a local model. All four
accept the same chat-completions request, so one function serves them all.

LLM_PROVIDER picks one. Blank uses the first one that is set up, in the order of
PROVIDERS. Keys and models come from .env only.

complete() returns the text, or raises LLMError with a message that is safe to
show: it never contains the key or the provider's raw response.
"""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass
from typing import Any

import httpx

logger = logging.getLogger(__name__)

DEFAULT_MAX_TOKENS = 6000
# Newer models spend part of the limit on thinking before they write. It is only a
# ceiling, so a generous one costs nothing when it is not used.
MIN_MAX_TOKENS = 8000
REASONING_EFFORTS = ("none", "minimal", "low", "medium", "high")


class LLMError(RuntimeError):
    """The AI call failed. `rate_limited` tells the API to answer 429 instead of 503."""

    def __init__(self, message: str, rate_limited: bool = False) -> None:
        super().__init__(message)
        self.rate_limited = rate_limited


@dataclass(frozen=True)
class Provider:
    name: str
    label: str
    url: str
    key_env: tuple[str, ...]  # the first one that is set is used
    model_env: tuple[str, ...]
    default_model: str
    token_param: str = "max_tokens"
    send_temperature: bool = True
    local: bool = False


PROVIDERS: dict[str, Provider] = {
    p.name: p
    for p in (
        Provider(
            name="openrouter",
            label="OpenRouter",
            url="https://openrouter.ai/api/v1/chat/completions",
            key_env=("OPENROUTER_API_KEY", "OPEN_ROUTER_API_KEY"),
            model_env=("OPENROUTER_MODEL", "OPEN_ROUTER_MODEL"),
            default_model="openai/gpt-6-luna",
        ),
        Provider(
            name="openai",
            label="OpenAI",
            url="https://api.openai.com/v1/chat/completions",
            key_env=("OPENAI_API_KEY",),
            model_env=("OPENAI_MODEL",),
            default_model="gpt-6-luna",
            token_param="max_completion_tokens",
        ),
        Provider(
            name="gemini",
            label="Gemini",
            url="https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
            key_env=("GEMINI_API_KEY",),
            model_env=("GEMINI_MODEL",),
            default_model="gemini-3.8-flash",
            send_temperature=False,  # Gemini 3 and later are tuned for their own default
        ),
        # Local: no key. It counts as set up once OLLAMA_MODEL is filled in.
        Provider(
            name="ollama",
            label="Ollama",
            url="/v1/chat/completions",  # appended to OLLAMA_BASE_URL
            key_env=(),
            model_env=("OLLAMA_MODEL",),
            default_model="",
            local=True,
        ),
    )
}

# Optional settings a model has rejected, so each is tried only once: {(provider, model): {"temperature"}}
_unsupported: dict[tuple[str, str], set[str]] = {}


def _env(*names: str) -> str:
    for name in names:
        value = (os.getenv(name) or "").strip()
        if value:
            return value
    return ""


def _is_configured(provider: Provider) -> bool:
    return bool(_env(*provider.model_env)) if provider.local else bool(_env(*provider.key_env))


def _model(provider: Provider) -> str:
    return _env(*provider.model_env) or provider.default_model


def _url(provider: Provider) -> str:
    if not provider.local:
        return provider.url
    base = _env("OLLAMA_BASE_URL") or "http://127.0.0.1:11434"
    return base.rstrip("/").removesuffix("/v1") + provider.url


def active_provider() -> Provider | None:
    """The provider to use, or None when nothing is set up. Raises LLMError for an unknown LLM_PROVIDER."""
    choice = _env("LLM_PROVIDER").lower()
    if choice:
        if choice not in PROVIDERS:
            raise LLMError(f"LLM_PROVIDER '{choice}' is not supported. Use one of: {', '.join(PROVIDERS)}")
        return PROVIDERS[choice]
    return next((p for p in PROVIDERS.values() if _is_configured(p)), None)


def _setup_hint(provider: Provider) -> str:
    return (provider.model_env if provider.local else provider.key_env)[0]


def status() -> dict[str, Any]:
    """Which provider is in use and which are set up. Never includes keys."""
    error = None
    try:
        active = active_provider()
    except LLMError as exc:
        active, error = None, str(exc)
    return {
        "configured": active is not None and _is_configured(active),
        "provider": active.name if active else None,
        "label": active.label if active else None,
        "model": (_model(active) or None) if active else None,
        "automatic": not _env("LLM_PROVIDER"),
        "error": error,
        "providers": [
            {
                "name": p.name,
                "label": p.label,
                "configured": _is_configured(p),
                "model": _model(p) or None,
                "env": _setup_hint(p),
                "local": p.local,
            }
            for p in PROVIDERS.values()
        ],
    }


def _reasoning(provider: Provider) -> dict[str, Any]:
    effort = _env("LLM_REASONING_EFFORT").lower() or "low"
    if effort not in REASONING_EFFORTS or provider.local:
        return {}
    if provider.name == "openrouter":
        return {"reasoning": {"effort": effort}}
    return {"reasoning_effort": effort}


def _payload(provider: Provider, model: str, system: str, prompt: str, max_tokens: int, temperature: float) -> dict:
    optional: dict[str, Any] = _reasoning(provider)
    if provider.send_temperature:
        optional["temperature"] = temperature
    rejected = _unsupported.get((provider.name, model), set())
    return {
        "model": model,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
        provider.token_param: max(max_tokens, MIN_MAX_TOKENS),
        **{key: value for key, value in optional.items() if key not in rejected},
    }


def _rejected_option(payload: dict[str, Any], body: str) -> str | None:
    """The optional setting a 400 response complains about, if any. Not every model has all of them."""
    for option, words in (("temperature", r"temperature"), ("reasoning_effort", r"reasoning|thinking"),
                          ("reasoning", r"reasoning|thinking")):
        if option in payload and re.search(words, body, re.IGNORECASE):
            return option
    return None


def _http_error(provider: Provider, model: str, code: int, body: str) -> LLMError:
    label = provider.label
    if code == 429:
        return LLMError(f"{label} rate limit or quota reached; retry in a moment", rate_limited=True)
    if code in (401, 403) or re.search(r"api[ _]key[ _](not[ _]valid|invalid)|valid api[ _]key", body, re.IGNORECASE):
        return LLMError(f"{label} key was rejected (HTTP {code})")
    if code == 402:
        return LLMError(f"{label} account is out of credits (HTTP 402)")
    if code == 404 or (code == 400 and re.search(r"model", body, re.IGNORECASE)):
        return LLMError(f"{label} could not use the model '{model}' (HTTP {code}). Check {provider.model_env[0]}")
    return LLMError(f"{label} request failed (HTTP {code})")


def _content(provider: Provider, data: Any) -> str:
    choices = data.get("choices") if isinstance(data, dict) else None
    if not choices:  # OpenRouter can report an upstream failure with HTTP 200
        error = data.get("error") if isinstance(data, dict) else None
        if isinstance(error, dict) and error.get("code") == 429:
            raise LLMError(f"{provider.label} rate limit or quota reached; retry in a moment", rate_limited=True)
        raise LLMError(f"{provider.label} returned no answer; try again")
    content = ((choices[0].get("message") or {}).get("content") or "").strip()
    # Every caller asks for JSON, so text that ends with } or a closing fence is complete.
    if choices[0].get("finish_reason") == "length" and not content.endswith(("}", "```")):
        raise LLMError(f"{provider.label} response was cut off before it was finished; try again")
    if not content:
        raise LLMError(f"{provider.label} returned an empty answer; try again")
    return content


async def complete(
    system: str,
    prompt: str,
    *,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    temperature: float = 0.6,
    timeout: float = 60.0,
) -> str:
    """One call to the active provider. Returns the text or raises LLMError."""
    provider = active_provider()
    if provider is None:
        keys = ", ".join(_setup_hint(p) for p in PROVIDERS.values())
        raise LLMError(f"No AI provider is configured. Set one of these in .env: {keys}")
    if not _is_configured(provider):
        raise LLMError(f"{provider.label} is not configured. Set {_setup_hint(provider)} in .env")

    model = _model(provider)
    key = _env(*provider.key_env)
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            while True:
                payload = _payload(provider, model, system, prompt, max_tokens, temperature)
                response = await client.post(_url(provider), json=payload, headers=headers)
                option = _rejected_option(payload, response.text) if response.status_code == 400 else None
                if option is None:
                    break
                logger.info("[LLM] %s does not accept %s for this model, retrying without it", provider.name, option)
                _unsupported.setdefault((provider.name, model), set()).add(option)
        if response.status_code >= 400:
            raise _http_error(provider, model, response.status_code, response.text)
        return _content(provider, response.json())
    except httpx.TimeoutException as exc:
        raise LLMError(f"{provider.label} did not answer within {timeout:.0f} seconds; try again") from exc
    except httpx.HTTPError as exc:
        hint = ". Is Ollama running?" if provider.local else ""
        raise LLMError(f"Cannot connect to {provider.label}{hint}") from exc
    except ValueError as exc:
        raise LLMError(f"{provider.label} returned an unreadable answer; try again") from exc
