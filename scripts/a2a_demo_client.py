"""A2A 1.0 demo client for Proscout.

Fetches the Agent Card, asks Proscout to prepare outreach drafts for a domain,
polls the task, answers an input-required pause with contact_index 0, and prints
the final drafts artifact. Nothing is ever sent.

    python scripts/a2a_demo_client.py --base-url http://127.0.0.1:8000 --key psk_... --domain notion.so
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import uuid
from typing import Any

import httpx

POLL_SECONDS = 3
MAX_WAIT_SECONDS = 15 * 60
TERMINAL = ("TASK_STATE_COMPLETED", "TASK_STATE_FAILED", "TASK_STATE_CANCELED", "TASK_STATE_REJECTED")


def short(state: str) -> str:
    return state.removeprefix("TASK_STATE_").lower().replace("_", "-")


def text_parts(message: dict[str, Any] | None) -> str:
    if not message:
        return ""
    return " ".join(p["text"] for p in message.get("parts", []) if isinstance(p.get("text"), str))


class Client:
    def __init__(self, base_url: str, key: str) -> None:
        self.http = httpx.Client(timeout=60)
        self.base_url = base_url.rstrip("/")
        self.key = key
        self.endpoint = f"{self.base_url}/a2a"

    def card(self) -> dict[str, Any]:
        response = self.http.get(f"{self.base_url}/.well-known/agent-card.json")
        response.raise_for_status()
        card = response.json()
        interfaces = card.get("supportedInterfaces") or []
        if interfaces:
            self.endpoint = interfaces[0]["url"]
        return card

    def call(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        response = self.http.post(
            self.endpoint,
            json={"jsonrpc": "2.0", "id": str(uuid.uuid4()), "method": method, "params": params},
            headers={"Authorization": f"Bearer {self.key}", "A2A-Version": "1.0"},
        )
        if response.status_code in (401, 403, 429):
            raise SystemExit(f"HTTP {response.status_code}: {response.json().get('error', {}).get('message')}")
        body = response.json()
        if "error" in body:
            error = body["error"]
            raise SystemExit(f"JSON-RPC error {error['code']}: {error['message']}")
        return body["result"]

    def send(self, parts: list[dict[str, Any]], task_id: str | None = None) -> dict[str, Any]:
        message: dict[str, Any] = {"role": "ROLE_USER", "messageId": str(uuid.uuid4()), "parts": parts}
        if task_id:
            message["taskId"] = task_id
        return self.call("SendMessage", {"message": message})


def main() -> int:
    parser = argparse.ArgumentParser(description="Proscout A2A 1.0 demo client")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--key", required=True, help="Proscout API key with the a2a:invoke scope")
    parser.add_argument("--domain", required=True, help="Company domain, for example notion.so")
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")  # draft text may hold characters a Windows console lacks

    client = Client(args.base_url, args.key)
    card = client.card()
    skill = (card.get("skills") or [{}])[0]
    print(f"Agent: {card['name']} {card['version']} | skill: {skill.get('name')}")
    print(f"Endpoint: {client.endpoint} (A2A {card['supportedInterfaces'][0]['protocolVersion']})")

    result = client.send([{"text": f"Prepare outreach drafts for {args.domain}"}])
    if "message" in result:
        print(f"Agent replied: {text_parts(result['message'])}")
        return 0
    task = result["task"]
    task_id = task["id"]
    print(f"Task {task_id}")
    last_state = None
    answered = False
    started = time.monotonic()
    while True:
        state = task["status"]["state"]
        if state != last_state:
            note = text_parts(task["status"].get("message"))
            print(f"  -> {short(state)}" + (f": {note}" if note else ""))
            last_state = state
        if state in TERMINAL:
            break
        if state == "TASK_STATE_INPUT_REQUIRED":
            data = next(
                (p["data"] for p in task["status"].get("message", {}).get("parts", []) if "data" in p), {}
            )
            candidates = data.get("candidates") or []
            if answered or not candidates:
                print("  The task needs input this client cannot give (no contact to choose). Finish it in Proscout.")
                return 1
            pick = candidates[0]
            print(f"  answering: contact_index 0 ({pick.get('name')}, {pick.get('title')})")
            task = client.send([{"data": {"contact_index": 0}}], task_id=task_id)["task"]
            answered = True
            continue
        if time.monotonic() - started > MAX_WAIT_SECONDS:
            print("  Gave up waiting.")
            return 1
        time.sleep(POLL_SECONDS)
        task = client.call("GetTask", {"id": task_id, "historyLength": 0})

    if task["status"]["state"] != "TASK_STATE_COMPLETED":
        return 1
    for artifact in task.get("artifacts", []):
        print(f"\nArtifact: {artifact.get('name')} ({artifact['artifactId']})")
        for part in artifact["parts"]:
            if "data" in part:
                print(json.dumps(part["data"], indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
