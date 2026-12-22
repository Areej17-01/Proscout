# Public API, webhooks, and A2A

Outside apps can **read and prepare**; only you can send. There is no endpoint that sends, approves,
or deletes, and no response contains an email address or phone number.

Everything is managed in the console under **Settings → Developers**.

## API keys

- **Format:** `psk_` followed by 32 random bytes. The key is shown once; Proscout stores only its
  SHA-256 hash and a 12-character prefix.
- **How to send it:** `Authorization: Bearer psk_...` or `X-API-Key: psk_...`.
- **Limits:** up to 10 active keys per user. Revoking a key takes effect on the next request.
- **Rate limit:** `PUBLIC_API_RATE_LIMIT_PER_MIN` (default 60) per key. When it is exceeded the API
  returns `429` with `Retry-After`.
- **Expiry:** optional, at 7, 30, 90 or 365 days. A key can also have a default campaign.

| Scope | Allows |
|---|---|
| `leads:read` | List and read leads |
| `leads:write` | Create leads (a duplicate domain returns the existing lead) |
| `pipeline:run` | Start research → persona → drafts and check the run |
| `drafts:read` | Read draft emails (any email address or phone number scrubbed) |
| `a2a:invoke` | Use the A2A server |

## REST endpoints

The base path is `/api/public`. Interactive docs are at `/api/public/docs`.

| Method | Path | Scope |
|---|---|---|
| `GET` | `/v1/me` | any |
| `GET` | `/v1/campaigns` | any |
| `POST` | `/v1/leads` | `leads:write` |
| `GET` | `/v1/leads?limit=&cursor=&status=&campaign_id=` | `leads:read` |
| `GET` | `/v1/leads/{id}` | `leads:read` |
| `POST` | `/v1/leads/{id}/pipeline` | `pipeline:run` |
| `GET` | `/v1/pipeline/runs/{id}` | `pipeline:run` |
| `GET` | `/v1/leads/{id}/drafts` | `drafts:read` |

Errors look like `{"error": {"code": "...", "message": "..."}}`. Every response carries an
`X-Request-Id` header. A resource that belongs to another user returns `404`.

```bash
curl -H "Authorization: Bearer $PROSCOUT_KEY" http://localhost:8000/api/public/v1/me
curl -X POST -H "Authorization: Bearer $PROSCOUT_KEY" -H "Content-Type: application/json" \
     -d '{"company_domain": "example.com"}' http://localhost:8000/api/public/v1/leads
```

## Outbound webhooks

- **Endpoints:** up to `WEBHOOK_MAX_ENDPOINTS` (default 5) per user, each subscribed to chosen events.
  The secret (`pws_...`) is shown once and can be rotated.

The available events:

| Area | Events |
|---|---|
| Email | `email.sent`, `followup.ready`, `send.problem` |
| Replies and outcomes | `reply.received`, `outcome.meeting_booked`, `outcome.lost`, `contact.unsubscribed` |
| Pipeline | `pipeline.completed`, `pipeline.failed`, `pipeline.input_required` |
| Signals | `signals.detected` |
| Testing | `webhook.test` |

Every delivery is a JSON envelope:

```json
{ "id": "...", "type": "...", "created_at": "2026-12-22T10:00:00.000Z", "data": { ... } }
```

It comes with these headers:

| Header | Contains |
|---|---|
| `X-Proscout-Event` | The event type |
| `X-Proscout-Delivery` | A delivery id. Use it to ignore duplicates. |
| `X-Proscout-Signature` | `t=UNIX,v1=HEX`, an HMAC-SHA256 of `"{t}.{raw body}"` |

Verify the signature like this:

```python
import hashlib, hmac, time

def verify(secret: str, header: str, raw_body: bytes, tolerance=300) -> bool:
    parts = dict(item.split("=", 1) for item in header.split(","))
    t = int(parts["t"])
    if abs(time.time() - t) > tolerance:
        return False  # too old: possible replay
    expected = hmac.new(secret.encode(), f"{t}.".encode() + raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, parts["v1"])
```

### Delivery rules

- **Retries:** a failed delivery is retried after 1 min, 5 min, 30 min and 2 h. It is abandoned after 5 attempts.
- **Disabling:** a `410` response, or 10 failures in a row, disables the endpoint. You can re-enable it in Settings.
- **Redirects** are not followed.
- **Address checks:** URLs must be `https`. Private, loopback, link-local and other internal addresses
  are rejected when the endpoint is saved and again before every delivery. Each request is pinned to
  the address that was checked.
- **Private data:** payloads contain no email addresses or phone numbers. The only exception is
  `contact_email` on `email.sent` and `reply.received`, and only for endpoints that opt in.
- **Turning delivery off:** set `WEBHOOK_DELIVERY_ENABLED=false` to queue events without sending them.

## A2A 1.0 server

| Item | Value |
|---|---|
| Agent card | `GET /.well-known/agent-card.json` (public, cached 5 min) |
| Endpoint | `POST /a2a`, JSON-RPC 2.0 with the API key and the `a2a:invoke` scope |
| Methods | `SendMessage`, `GetTask`, `CancelTask` |
| Version | `A2A-Version: 1.0`. Any other version returns `-32009`. |
| Not supported | Streaming, push notifications, `ListTasks`, and the extended card (`-32004`) |

**SendMessage** takes a message that names a company domain. Proscout creates or finds the lead and
starts the pipeline. It returns a task.

**GetTask** reports the task's progress:

| Pipeline status | Task state |
|---|---|
| Queued or running | `TASK_STATE_WORKING` |
| Waiting for you | `TASK_STATE_INPUT_REQUIRED` |
| Done | `TASK_STATE_COMPLETED`, with an "Outreach drafts" artifact |
| Failed | `TASK_STATE_FAILED` |
| Canceled | `TASK_STATE_CANCELED` |

To continue a task in `TASK_STATE_INPUT_REQUIRED`, send a message with the same `taskId` and a
data part `{"contact_index": 0}`.

Try it end to end:

```bash
python scripts/a2a_demo_client.py --base-url http://localhost:8000 --key psk_... --domain example.com
```

## Reaching it from outside

Other apps cannot reach `localhost`. Set `APP_BASE_URL` to a public HTTPS URL, either a deployment
or a tunnel. The agent card and the docs links use that URL.
