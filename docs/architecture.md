# Architecture

Proscout is one FastAPI app backed by PostgreSQL, with:

- a static console in `frontend/`
- specialized agents in `agents/`
- a LangGraph pipeline in `orchestrator/`
- background loops started in the app's lifespan

## Layers

| Layer | Where | Notes |
|---|---|---|
| Console | `frontend/` | Static HTML/CSS/JS, no build step, served at `/app`. Clerk sign-in. |
| Console API | `api/` | `/api/v1/*`, authenticated with Clerk. |
| Public API | `api/public_api.py` | Sub-app mounted at `/api/public`, with its own docs. Uses hashed API keys. |
| A2A server | `api/a2a.py` | `/.well-known/agent-card.json` and JSON-RPC at `/a2a`. |
| Inbound webhooks | `api/webhooks_resend.py`, `api/webhooks_twilio.py` | Signature-checked and idempotent. |
| Orchestrator | `orchestrator/` | LangGraph state graph plus the run manager. |
| Agents | `agents/` | See [agents.md](agents.md). |
| Services | `services/` | Sequences, signals, memory, notifier, CRM sync, outbound webhooks, API keys. |
| Integrations | `integrations/` | Thin clients: LLM, Resend, Slack, HubSpot, Notion, Twilio, Pinecone, Qdrant, Tavily. |
| Evaluation | `evaluation/` | See [evaluation.md](evaluation.md). |
| Data | PostgreSQL (Alembic), Redis, Pinecone or Qdrant | |

How each data store is used:

- **PostgreSQL:** the system of record, migrated with Alembic.
- **Redis:** caches research and personas.
- **Pinecone or Qdrant:** conversation memory, searchable by meaning (see [memory.md](memory.md)).

## Pipeline

`orchestrator/graph.py` builds this graph:

```text
(entry picks the first step needed)
research_company -> find_contacts -> choose_contact -> build_persona -> write_message -> finish
```

After every node, a conditional edge goes to END when the run must halt: an error, or a decision
needed from a person.

`orchestrator/runner.py` starts runs, enforces the per-user daily cap and concurrency limit, and
records every step on the `pipeline_runs` row. There is no checkpointer, so a paused run resumes as
a new run linked by `parent_run_id`.

Runs are started from these triggers:

| Trigger | Started by |
|---|---|
| `manual` | The console |
| `signal` | An approved signal |
| `resume` | Continuing a paused run |
| `api` | The Public API |
| `a2a` | The A2A server |

`GET /api/v1/pipeline/graph` returns the graph for display.

## Background loops

These start in `main.py`'s lifespan and are cancelled on shutdown:

- **Follow-up scheduler:** drafts due follow-ups and never sends them.
- **Signal autoscan:** scans for signals on each campaign's schedule, within the query budget.
- **Webhook delivery:** sends queued outbound webhooks with retries. Workers claim rows with
  `FOR UPDATE SKIP LOCKED`, so several processes can run it safely.

## Event fan-out

Pipeline events call one-line hooks that return immediately. The work then runs in a background
task with its own database session, so a slow or broken destination never blocks the main flow.

| Hook | Where it sends |
|---|---|
| `notify_bg` | Slack |
| `sync_bg` | HubSpot |
| `emit_*_bg` | Outbound webhooks |

## Privacy and safety defaults

- **Slack, the activity feed and webhooks never receive email addresses, phone numbers or message bodies.**
  - Exception: an endpoint that opts in gets `contact_email` on `email.sent` and `reply.received`.
- **Tokens, API keys and webhook secrets are never logged.** API keys are stored only as SHA-256 hashes.
- **`EMAIL_MODE=test` routes every email to your own inbox.** `WHATSAPP_MODE=dry_run` makes no Twilio calls.
- **`ENVIRONMENT=development` enables the `/api/v1/dev/*` simulators.** Set `production` when you deploy.
