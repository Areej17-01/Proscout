# Integrations

Clients live in `integrations/`. Each one validates its configuration at the boundary, never
logs tokens, and returns normalized data so agents don't see vendor payloads.

| Service | Client | Configured in | Used for |
|---|---|---|---|
| OpenRouter, OpenAI, Gemini, Ollama | `llm_client.py` | `.env` (`LLM_PROVIDER` and the keys) | All writing and analysis |
| Apollo, Prospeo, Clearbit, Tavily | `agents/lead_researcher.py`, `tavily_client.py` | `.env` | Research and signals |
| Resend | `resend_client.py` | `.env` | Sending, plus delivery events through a signed webhook |
| Pinecone or Qdrant | `pinecone_memory.py`, `qdrant_memory.py` | `.env` | Conversation memory ([memory.md](memory.md)) |
| Slack | `slack_client.py` | Settings → Integrations | Alerts through an incoming webhook |
| HubSpot | `hubspot_client.py` | Settings → Integrations | One-way CRM logging |
| Notion | `notion_client.py` | Settings → Integrations | Playbooks and loss reports |
| Twilio WhatsApp | `twilio_whatsapp.py` | Settings → Integrations | Consent-based WhatsApp conversations |

Notes on each service:

- **Slack:** sends to `hooks.slack.com` URLs only, and is rate limited. Messages never contain emails or message bodies.
- **HubSpot:** push only. Proscout never overwrites a field that already has a value.
- **Notion:** reads playbook pages and writes only loss reports.
- **Twilio WhatsApp:** has `dry_run`, `sandbox` and `live` modes.

## Inbound webhooks

| Route | Source | Protection |
|---|---|---|
| `POST /webhooks/resend` | Resend delivery events | Svix signature (`RESEND_WEBHOOK_SECRET`); idempotent on the event id |
| `POST /webhooks/twilio/whatsapp` and `/status` | Twilio | `X-Twilio-Signature`, checked against the public URL |

Both need a public HTTPS URL (`APP_BASE_URL`). Locally, use a tunnel.

In development, `/api/v1/dev/*` simulators let you test without real webhooks.

## Outbound: Public API, webhooks, A2A

Outside apps connect through API keys, signed webhooks, and the A2A server. See [public-api.md](public-api.md).
