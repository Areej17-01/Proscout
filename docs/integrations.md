# Integrations

Clients live in `integrations/`. Each one validates its configuration at the boundary, never
logs tokens, and returns normalized data so agents don't see vendor payloads.

| Service | Client | Configured in | Used for |
|---|---|---|---|
| OpenRouter, OpenAI, Gemini, Ollama | `llm_client.py` | `.env` (`LLM_PROVIDER` and the keys) | All writing and analysis |
| Apollo, Prospeo, Clearbit, Tavily | `agents/lead_researcher.py`, `tavily_client.py` | `.env` | Research and signals |
| Resend | `resend_client.py` | `.env` | Sending, plus delivery events through a signed webhook |
| Pinecone or Qdrant | `pinecone_memory.py`, `qdrant_memory.py` | `.env` | Conversation memory ([memory.md](memory.md)) |
| Slack | `slack_client.py` | Settings → Integrations (one-click or paste) | Alerts through an incoming webhook |
| HubSpot | `hubspot_client.py` | Settings → Integrations (one-click or paste) | One-way CRM logging |
| Notion | `notion_client.py` | Settings → Integrations (one-click or paste) | Playbooks and loss reports |
| Twilio WhatsApp | `twilio_whatsapp.py` | Settings → Integrations | Consent-based WhatsApp conversations |

Notes on each service:

- **Slack:** sends to `hooks.slack.com` URLs only, and is rate limited. Messages never contain emails or message bodies.
- **HubSpot:** push only. Proscout never overwrites a field that already has a value.
- **Notion:** reads playbook pages and writes only loss reports.
- **Twilio WhatsApp:** has `dry_run`, `sandbox` and `live` modes.

## One-click Connect (sign in instead of pasting keys)

Slack, HubSpot and Notion can be connected the way Claude's connectors work. You click
**Connect with Slack**, sign in to the service, approve access, and you're sent back to Proscout.
This is OAuth 2.0 (authorization code flow), built in `services/oauth.py` and `api/oauth.py`.

**To turn it on**, do this once per service, as whoever runs Proscout:

1. Register an app with the service:
   - **Slack:** create an app at api.slack.com/apps and add the `incoming-webhook` scope.
   - **HubSpot:** create an app with OAuth and add the 9 CRM scopes listed in Settings.
   - **Notion:** create a public integration.
2. Set the app's redirect URL to `{APP_BASE_URL}/api/v1/oauth/<slack|hubspot|notion>/callback`.
   Settings shows this exact URL with a Copy button.
3. Put the client id and secret in `.env`:
   - `SLACK_CLIENT_ID` and `SLACK_CLIENT_SECRET`
   - `HUBSPOT_CLIENT_ID` and `HUBSPOT_CLIENT_SECRET`
   - `NOTION_CLIENT_ID` and `NOTION_CLIENT_SECRET`
4. Restart the app.

If a service has no client id, its card keeps the paste-a-token setup. Pasting a token is always
available under "Use … instead".

**How the sign-in is protected:**

- **Starting:** a one-time ticket, valid for 60 seconds, starts the sign-in.
- **Signed state:** the `state` sent to the provider is HMAC-signed with `OAUTH_STATE_SECRET`
  (or `UNSUBSCRIBE_SECRET`), expires after 10 minutes, and works only once.
- **Same browser:** an HttpOnly, SameSite=Lax cookie ties the sign-in to the browser that started
  it, so someone can't trick you into connecting their account.
- **No secrets exposed:** client secrets, codes and tokens are never logged or returned to the browser.

**Per service:**

| Service | What you get | Notes |
|---|---|---|
| Slack | A webhook for the channel you pick | Slack requires an **https** redirect URL, so use a deployment or a tunnel and set `APP_BASE_URL` to it. Disconnecting revokes the token at Slack. |
| HubSpot | Access and refresh tokens | Access tokens last 30 minutes and are refreshed automatically before each sync. Disconnecting revokes the refresh token. `http://localhost` works for development. |
| Notion | An access token for the pages you choose during sign-in | Notion documents no revoke endpoint. Remove access in Notion's settings. |

Twilio has no third-party sign-in flow, so WhatsApp keeps using the Account SID and auth token.

Tokens are stored in the database as they are today. Encrypting them is planned with the
deployment hardening.

## Inbound webhooks

| Route | Source | Protection |
|---|---|---|
| `POST /webhooks/resend` | Resend delivery events | Svix signature (`RESEND_WEBHOOK_SECRET`); idempotent on the event id |
| `POST /webhooks/twilio/whatsapp` and `/status` | Twilio | `X-Twilio-Signature`, checked against the public URL |

Both need a public HTTPS URL (`APP_BASE_URL`). Locally, use a tunnel.

In development, `/api/v1/dev/*` simulators let you test without real webhooks.

## Outbound: Public API, webhooks, A2A

Outside apps connect through API keys, signed webhooks, and the A2A server. See [public-api.md](public-api.md).
