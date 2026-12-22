"""A2A 1.0 server (Feature 23): the public Agent Card and a JSON-RPC 2.0 endpoint.

Implements A2A 1.0 only (PascalCase methods, TASK_STATE_* / ROLE_* enums,
camelCase JSON, kind-less parts). SendMessage always returns at once; clients
poll GetTask. Nothing here can send, approve or delete.
"""

from __future__ import annotations

import json
import logging
import os
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select

from database.connection import AsyncSessionLocal
from database.models import Lead, PipelineRun
from orchestrator import nodes, runner
from orchestrator.runner import PipelineError
from services import a2a_adapter as adapter
from services.a2a_adapter import RpcError
from services.api_keys import ApiError, Principal, authenticate, new_request_id

logger = logging.getLogger(__name__)

router = APIRouter(tags=["a2a"])

SKILL = {
    "id": adapter.SKILL_ID,
    "name": "Prepare outreach drafts",
    "description": (
        "Given a company domain, researches the company, finds likely decision makers, builds a buyer persona "
        "and prepares email DRAFTS. Nothing is ever sent. May pause with input-required when several contacts "
        "are plausible."
    ),
    "tags": ["sales", "outbound", "research", "email-drafts", "lead-research"],
    "examples": ["Prepare outreach drafts for stripe.com"],
    "inputModes": ["text/plain", "application/json"],
    "outputModes": ["application/json", "text/plain"],
}
NO_DOMAIN_TEXT = "Send a company domain, for example: Prepare outreach drafts for stripe.com"


def base_url() -> str:
    return (os.getenv("APP_BASE_URL") or "http://localhost:8000").strip().rstrip("/")


def agent_card() -> dict[str, Any]:
    """Public, no user data. Shapes follow the A2A 1.0 AgentCard (a2a.proto)."""
    base = base_url()
    return {
        "name": "Proscout",
        "description": (
            "Proscout is an outbound sales assistant. It researches a company, finds likely decision makers, "
            "builds a buyer persona and prepares email drafts for a human to review. It never sends anything."
        ),
        "supportedInterfaces": [
            {"url": f"{base}/a2a", "protocolBinding": "JSONRPC", "protocolVersion": adapter.PROTOCOL_VERSION}
        ],
        "provider": {"organization": "Proscout", "url": base},
        "version": "1.0.0",
        "documentationUrl": f"{base}/api/public/docs",
        "capabilities": {"streaming": False, "pushNotifications": False, "extendedAgentCard": False},
        "securitySchemes": {
            "proscoutApiKey": {
                "httpAuthSecurityScheme": {
                    "scheme": "Bearer",
                    "bearerFormat": "Proscout API key (psk_...)",
                    "description": "A Proscout API key with the a2a:invoke scope. Create one in Settings -> Developers.",
                }
            }
        },
        "securityRequirements": [{"schemes": {"proscoutApiKey": {"list": ["a2a:invoke"]}}}],
        "defaultInputModes": ["text/plain", "application/json"],
        "defaultOutputModes": ["application/json", "text/plain"],
        "skills": [SKILL],
    }


@router.get("/.well-known/agent-card.json", include_in_schema=False)
async def well_known_card() -> JSONResponse:
    return JSONResponse(agent_card(), headers={"Cache-Control": "public, max-age=300"})


# ---------------------------------------------------------------- JSON-RPC plumbing


def rpc_result(rpc_id: Any, result: Any, request_id: str) -> JSONResponse:
    return JSONResponse({"jsonrpc": "2.0", "id": rpc_id, "result": result}, headers={"X-Request-Id": request_id})


def rpc_error(rpc_id: Any, error: RpcError, request_id: str) -> JSONResponse:
    return JSONResponse({"jsonrpc": "2.0", "id": rpc_id, "error": error.body()}, headers={"X-Request-Id": request_id})


def log(method: str, task_id: Any, state: str) -> None:
    logger.info("[A2A] method=%s task=%s state=%s", method, task_id or "-", state)


@router.post("/a2a")
async def a2a_endpoint(request: Request) -> JSONResponse:
    request_id = new_request_id()
    try:
        principal = await authenticate(request, "a2a:invoke")
    except ApiError as exc:
        # HTTP-level auth failures (401/403/429), as the A2A spec maps them.
        return JSONResponse(exc.body(), status_code=exc.status, headers={**exc.headers, "X-Request-Id": request_id})

    raw = await request.body()
    try:
        payload = json.loads(raw or b"")
    except (json.JSONDecodeError, UnicodeDecodeError):
        log("-", None, "parse_error")
        return JSONResponse(
            {"jsonrpc": "2.0", "id": None, "error": {"code": adapter.PARSE_ERROR, "message": "Parse error"}},
            status_code=400,
            headers={"X-Request-Id": request_id},
        )

    rpc_id = payload.get("id") if isinstance(payload, dict) else None
    method = payload.get("method") if isinstance(payload, dict) else None
    try:
        if (
            not isinstance(payload, dict)
            or payload.get("jsonrpc") != "2.0"
            or not isinstance(method, str)
            or not isinstance(rpc_id, (str, int))
            or isinstance(rpc_id, bool)
        ):
            raise RpcError(adapter.INVALID_REQUEST, "Invalid Request: expected a JSON-RPC 2.0 request with jsonrpc, id and method")
        version = request.headers.get("a2a-version")
        if version is not None and version.strip() != adapter.PROTOCOL_VERSION:
            # An empty value means 0.3 under the 1.0 spec; this server speaks 1.0 only.
            raise RpcError(
                adapter.VERSION_NOT_SUPPORTED,
                f"A2A version {version.strip() or '0.3'} is not supported; this agent speaks A2A 1.0",
                {"supported": adapter.SUPPORTED_VERSIONS},
            )
        params = payload.get("params") or {}
        if not isinstance(params, dict):
            raise RpcError(adapter.INVALID_PARAMS, "params must be an object")
        if method == "SendMessage":
            result = await send_message(principal, params)
        elif method == "GetTask":
            result = await get_task(principal, params)
        elif method == "CancelTask":
            result = await cancel_task(principal, params)
        elif method in adapter.UNSUPPORTED_METHODS:
            raise RpcError(adapter.UNSUPPORTED_OPERATION, f"{method} is not supported by this agent")
        else:
            raise RpcError(adapter.METHOD_NOT_FOUND, f"Method not found: {str(method)[:60]}")
        return rpc_result(rpc_id, result, request_id)
    except RpcError as exc:
        log(str(method or "-")[:40], None, f"error {exc.code}")
        return rpc_error(rpc_id, exc, request_id)
    except Exception:  # noqa: BLE001
        logger.exception("[A2A] internal error")
        return rpc_error(rpc_id, RpcError(adapter.INTERNAL_ERROR, "Internal error"), request_id)


# ---------------------------------------------------------------- methods


def cap_error(exc: PipelineError) -> RpcError:
    if exc.status == 429:
        return RpcError(adapter.SERVER_ERROR, exc.message, {"limit": exc.message})
    if exc.status == 404:
        return RpcError(adapter.INVALID_PARAMS, exc.message)
    return RpcError(adapter.SERVER_ERROR, exc.message)


async def send_message(principal: Principal, params: dict[str, Any]) -> dict[str, Any]:
    message = adapter.validate_user_message(params.get("message"))
    task_id = message.get("taskId")
    if task_id:
        return await continue_task(principal, message, task_id)

    domain, campaign_id, campaign_given = adapter.read_request(message)
    context_id = message.get("contextId") if isinstance(message.get("contextId"), str) else None
    if domain is None:
        log("SendMessage", None, "no_domain")
        return {"message": adapter.agent_message(NO_DOMAIN_TEXT, context_id=context_id)}
    async with AsyncSessionLocal() as db:
        try:
            lead, _created = await adapter.create_or_find_lead(
                db,
                principal.user_id,
                company_domain=domain,
                campaign_id=campaign_id if campaign_given else principal.default_campaign_id,
            )
        except ApiError as exc:
            raise RpcError(adapter.INVALID_PARAMS, exc.message) from exc
        lead_id = lead.id
    try:
        run_id = await runner.start_run(principal.user_id, lead_id, "a2a", False)
    except PipelineError as exc:
        if exc.status == 409 and "drafts already exist" in exc.message.lower():
            return {
                "message": adapter.agent_message(
                    f"Drafts already exist for {domain}. Review them in Proscout.",
                    {"lead_id": str(lead_id), "domain": domain},
                    context_id=context_id,
                )
            }
        if exc.status == 409:
            return {
                "message": adapter.agent_message(f"Nothing to start for {domain}: {exc.message}", {"lead_id": str(lead_id)}, context_id=context_id)
            }
        raise cap_error(exc) from exc
    async with AsyncSessionLocal() as db:
        await adapter.link_run(db, run_id, principal.key_id, "a2a", message.get("messageId"))
        root = await db.get(PipelineRun, run_id)
        task = await adapter.build_task(db, root, 0)
    log("SendMessage", run_id, task["status"]["state"])
    return {"task": task}


async def continue_task(principal: Principal, message: dict[str, Any], task_id: Any) -> dict[str, Any]:
    async with AsyncSessionLocal() as db:
        root = await adapter.find_task_root(db, principal.user_id, task_id)
        if root is None:
            raise RpcError(adapter.TASK_NOT_FOUND, "Task not found")
        latest = (await adapter.run_chain(db, root))[-1]
        if latest.status != "input-required":
            raise RpcError(adapter.INVALID_PARAMS, "Task is not waiting for input")
        info = latest.input_required if isinstance(latest.input_required, dict) else {}
        candidates = [c for c in info.get("candidates") or [] if isinstance(c, dict)]
        answer = next(iter(adapter.data_parts(message)), None)
        if answer is None:
            raise RpcError(adapter.INVALID_PARAMS, 'Reply with a data part: {"contact_index": n} or {"continue": true}')
        if "contact_index" in answer:
            index = answer.get("contact_index")
            if not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < len(candidates):
                raise RpcError(adapter.INVALID_PARAMS, f"contact_index must be between 0 and {max(len(candidates) - 1, 0)}" if candidates else "There are no contacts to choose from")
            # The lead stores one primary contact today, so candidate 0 is always the
            # current contact. Choosing another would need a stored contact list.
            lead = await db.get(Lead, latest.lead_id)
            chosen = candidates[index]
            if lead is None or (chosen.get("name") or "") != (lead.contact_name or ""):
                raise RpcError(adapter.INVALID_PARAMS, "That contact is no longer available; use contact_index 0")
        elif answer.get("continue") is not True:
            raise RpcError(adapter.INVALID_PARAMS, 'Reply with a data part: {"contact_index": n} or {"continue": true}')
        elif not candidates:
            raise RpcError(adapter.INVALID_PARAMS, "There is no contact to continue with. Add one in Proscout first.")
        parent_id, lead_id = latest.id, latest.lead_id
    try:
        run_id = await runner.start_run(principal.user_id, lead_id, "resume", True, parent_run_id=parent_id)
    except PipelineError as exc:
        if exc.status == 409:
            raise RpcError(adapter.SERVER_ERROR, exc.message) from exc
        raise cap_error(exc) from exc
    async with AsyncSessionLocal() as db:
        await adapter.link_run(db, run_id, principal.key_id, "a2a", message.get("messageId"))
        root = await db.get(PipelineRun, root.id)
        task = await adapter.build_task(db, root, 0)
    # The new run is queued; report it as working, as the protocol expects after input.
    if task["status"]["state"] == "TASK_STATE_SUBMITTED":
        task["status"]["state"] = "TASK_STATE_WORKING"
    log("SendMessage", root.id, task["status"]["state"])
    return {"task": task}


async def get_task(principal: Principal, params: dict[str, Any]) -> dict[str, Any]:
    history_length = adapter.parse_history_length(params)
    async with AsyncSessionLocal() as db:
        root = await adapter.find_task_root(db, principal.user_id, params.get("id"))
        if root is None:
            raise RpcError(adapter.TASK_NOT_FOUND, "Task not found")
        task = await adapter.build_task(db, root, history_length)
    log("GetTask", root.id, task["status"]["state"])
    return task


async def cancel_task(principal: Principal, params: dict[str, Any]) -> dict[str, Any]:
    async with AsyncSessionLocal() as db:
        root = await adapter.find_task_root(db, principal.user_id, params.get("id"))
        if root is None:
            raise RpcError(adapter.TASK_NOT_FOUND, "Task not found")
        latest = (await adapter.run_chain(db, root))[-1]
        if latest.status == "input-required":
            # A paused task is not terminal in A2A: canceling it just closes the pause.
            latest.status = "canceled"
            latest.summary = "Canceled by the A2A client while waiting for input"
            await db.commit()
            task = await adapter.build_task(db, root, 0)
            log("CancelTask", root.id, task["status"]["state"])
            return task
        if latest.status not in nodes.ACTIVE_STATUSES:
            raise RpcError(adapter.TASK_NOT_CANCELABLE, f"Task cannot be canceled in state {adapter.map_state(latest.status)}")
        latest_id = latest.id
    try:
        await runner.cancel_run(principal.user_id, latest_id)
    except PipelineError as exc:
        raise RpcError(adapter.TASK_NOT_CANCELABLE, exc.message) from exc
    async with AsyncSessionLocal() as db:
        root = await db.get(PipelineRun, root.id)
        task = await adapter.build_task(db, root, 0)
    log("CancelTask", root.id, task["status"]["state"])
    return task
