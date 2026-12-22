"""The judge's model call. integrations/llm_client.complete has no model override, so
when EVAL_JUDGE_MODEL is set the judge calls OpenRouter here with that model,
reusing llm_client's payload and error helpers. When it is blank the judge uses
the writers' own provider and model, and the run is flagged
judge_same_as_generator.
"""

from __future__ import annotations

import logging
import os

import httpx

from integrations import llm_client
from integrations.llm_client import LLMError

logger = logging.getLogger(__name__)

JUDGE_TIMEOUT = 90.0
JUDGE_MAX_TOKENS = 1500


def configured_judge_model() -> str:
    return (os.getenv("EVAL_JUDGE_MODEL") or "").strip()


def generator_model() -> str | None:
    return llm_client.status().get("model")


def judge_model() -> str | None:
    return configured_judge_model() or generator_model()


def judge_same_as_generator() -> bool:
    configured = configured_judge_model()
    return not configured or configured == generator_model()


def judge_setup_error() -> str | None:
    """Why the judge cannot run, or None."""
    if configured_judge_model():
        provider = llm_client.PROVIDERS["openrouter"]
        if not llm_client._env(*provider.key_env):
            return "EVAL_JUDGE_MODEL is an OpenRouter model id, but OPENROUTER_API_KEY is not set"
        return None
    if not llm_client.status().get("configured"):
        return "No AI provider is configured"
    return None


async def judge_complete(system: str, prompt: str) -> str:
    """One judge call at temperature 0. Returns the text or raises LLMError."""
    model = configured_judge_model()
    if not model:
        return await llm_client.complete(system, prompt, max_tokens=JUDGE_MAX_TOKENS, temperature=0, timeout=JUDGE_TIMEOUT)

    provider = llm_client.PROVIDERS["openrouter"]
    key = llm_client._env(*provider.key_env)
    if not key:
        raise LLMError("EVAL_JUDGE_MODEL needs OPENROUTER_API_KEY")
    try:
        async with httpx.AsyncClient(timeout=JUDGE_TIMEOUT) as client:
            while True:
                payload = llm_client._payload(provider, model, system, prompt, JUDGE_MAX_TOKENS, 0)
                response = await client.post(provider.url, json=payload, headers={"Authorization": f"Bearer {key}"})
                option = llm_client._rejected_option(payload, response.text) if response.status_code == 400 else None
                if option is None:
                    break
                logger.info("[Eval] judge model does not accept %s, retrying without it", option)
                llm_client._unsupported.setdefault((provider.name, model), set()).add(option)
        if response.status_code >= 400:
            raise llm_client._http_error(provider, model, response.status_code, response.text)
        return llm_client._content(provider, response.json())
    except httpx.TimeoutException as exc:
        raise LLMError(f"The judge model did not answer within {JUDGE_TIMEOUT:.0f} seconds") from exc
    except httpx.HTTPError as exc:
        raise LLMError("Cannot connect to OpenRouter for the judge") from exc
    except ValueError as exc:
        raise LLMError("The judge model returned an unreadable answer") from exc
