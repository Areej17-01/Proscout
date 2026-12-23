<div align="center">

<img src="docs/assets/logo-cat-peek.svg" alt="Proscout logo" width="140"/>

# Proscout

### Turn buyer movement into booked conversations.

**Open-source AI sales research and outreach.**
Proscout researches every lead, profiles the decision maker, and writes evidence-backed outreach
that reads like it came from your best rep, then sends it safely from your own stack.

<br/>

![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-async-009688?logo=fastapi&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16-4169E1?logo=postgresql&logoColor=white)
![Redis](https://img.shields.io/badge/Redis-cache-DC382D?logo=redis&logoColor=white)
![Clerk](https://img.shields.io/badge/Auth-Clerk-6C47FF?logo=clerk&logoColor=white)
![License](https://img.shields.io/badge/License-MIT-black)

[Features](#features) · [How it works](#how-it-works) · [Skills](#skills-for-claude-code) · [Quickstart](#quickstart) · [API](#api-reference) · [Configuration](#configuration) · [Roadmap](#roadmap)

<br/>

<img src="docs/assets/proscout-landing.gif" alt="Proscout landing page: a buying signal is picked up, the account is researched and scored, an email is drafted, approved and sent, and follow-ups are scheduled" width="900"/>

</div>

---

## Why Proscout

Outbound teams spend 20–40 minutes researching each prospect, then send emails that still sound generic.
AI SDR tools promise to fix this, but they're closed, expensive, and known for **inventing personalization**.

Proscout takes a different approach:

| | Typical AI SDR | **Proscout** |
|---|---|---|
| **Source code** | Closed | **Open source (MIT)** and self-hostable |
| **Data ownership** | Lives in the vendor's cloud | **Your database, your API keys** |
| **Personalization** | Opaque, often hallucinated | **Grounded in live data, with every inference labeled** |
| **Sending** | Fire-and-forget | **Human approval plus built-in compliance safeguards** |
| **Cost** | $1k–$45k per year | Pay data and LLM providers **at cost** |

---

## Features

<table>
<tr>
<td width="50%" valign="top">

### 🎯 AI-generated ICP
Paste a few of your best customers' domains. Proscout analyzes them and writes a precise
**Ideal Customer Profile** and target titles for the campaign.

</td>
<td width="50%" valign="top">

### 🔎 Deep lead research
Waterfall enrichment across **Apollo, Prospeo, Clearbit, and Tavily**: firmographics, tech stack,
verified decision-maker emails, and recent news, hiring, funding, and leadership signals.

</td>
</tr>
<tr>
<td valign="top">

### 🧠 Psychographic personas
A buyer profile for every contact: communication style, priorities, pain points, likely objections,
email do's and don'ts, best send time, and a 5-factor fit score.

</td>
<td valign="top">

### ✍️ Evidence-backed messaging
Three distinct email variants per lead, each with its own angle and subject line. The writer
**uses only facts it was given** and never invents metrics, customers, or events.

</td>
</tr>
<tr>
<td valign="top">

### 🛡️ Safe, compliant sending
Human approval before every send, signed one-click unsubscribe, a suppression list, a 7-day
duplicate guard, daily send limits, campaign pause, and a test mode.

</td>
<td valign="top">

### 📊 Full audit trail
Every agent run is logged with its inputs, outputs, duration, and cache status, so you can see
exactly why Proscout said what it said.

</td>
</tr>
<tr>
<td valign="top">

### 📡 Buying-signal watcher
Scans for hiring, funding, and leadership news that matches each campaign's ICP, scores the fit,
and queues the company for your review. Budgeted per scan and per day.

</td>
<td valign="top">

### 🔁 Pipeline orchestration
One click (or one approved signal) runs research → persona → drafts as a tracked pipeline.
It pauses to ask when it needs you, and enforces daily and concurrency caps.

</td>
</tr>
<tr>
<td valign="top">

### 📬 Follow-ups and delivery tracking
Scheduled follow-up sequences that are **drafted, never auto-sent**. Opens, clicks, bounces,
and replies arrive through signed Resend webhooks and stop the sequence when they should.

</td>
<td valign="top">

### 🧩 Conversation memory
Every email, reply, and note is stored and searchable by meaning (Pinecone, or Qdrant running
locally), so later drafts remember what was already said.

</td>
</tr>
<tr>
<td valign="top">

### 🔗 Integrations
Slack notifications, HubSpot CRM logging, Notion playbooks and loss reports, and consent-based
WhatsApp conversations through Twilio. Slack, HubSpot, and Notion connect with **one-click sign-in**.

</td>
<td valign="top">

### 📉 Lost-deal analysis
When a lead says no or goes cold, code computes the facts, the model explains them with cited
sources, and unsupported reasons are rejected. Patterns roll up into Insights.

</td>
</tr>
<tr>
<td valign="top">

### 🧪 Evaluation framework
Test suites for the writer, the claim guard, and reply intent, with an LLM judge from a different
model family, baselines, run comparison, and human calibration.

</td>
<td valign="top">

### 🔌 Public API, webhooks, and A2A
Scoped API keys, signed outbound webhooks, and an A2A 1.0 agent server. Outside apps can **read and
prepare**; only you can send.

</td>
</tr>
</table>

---

## How it works

```mermaid
flowchart LR
    A([🎯 Campaign<br/>+ AI ICP]) --> B([📥 Leads<br/>manual · CSV · API · A2A])
    S([📡 Signal Watcher]) -->|approved signal| B
    B --> C([🔎 Lead Researcher])
    C --> D([🧠 Persona Builder])
    D --> E([✍️ Message Writer<br/>3 variants])
    E --> F{👤 Human<br/>approval}
    F -->|approved| G([🛡️ Outreach Executor])
    G --> H([📨 Inbox])
    H -->|opens · replies · bounces| T([📬 Sequences<br/>+ follow-up drafts])
    T --> F
    T -->|lost / gone cold| L([📉 Loss Analyzer])

    style A fill:#EEF2FF,stroke:#6366F1,color:#1E1B4B
    style S fill:#ECFEFF,stroke:#06B6D4,color:#083344
    style C fill:#ECFEFF,stroke:#06B6D4,color:#083344
    style D fill:#F5F3FF,stroke:#8B5CF6,color:#2E1065
    style E fill:#FDF4FF,stroke:#D946EF,color:#4A044E
    style F fill:#FFFBEB,stroke:#F59E0B,color:#451A03
    style G fill:#F0FDF4,stroke:#22C55E,color:#052E16
```

Research → persona → drafts runs as an orchestrated **pipeline** (`/api/v1/pipeline/graph` returns
the graph). Every send, including every follow-up, still waits for a human.

### 1. Lead research: grounded, not guessed

```mermaid
flowchart TD
    L[Lead: company + domain] --> R{Redis cache<br/>30-day TTL}
    R -->|hit| P[Company profile]
    R -->|miss| AP[Apollo<br/>firmographics]
    AP --> PR[Prospeo<br/>verified decision makers]
    PR --> CB[Clearbit<br/>fallback]
    CB --> TV[Tavily<br/>recent news & signals]
    TV --> LLM[LLM synthesis<br/>evidence only]
    LLM --> P
    P --> DB[(PostgreSQL)]
```

Every AI-derived field carries a `data_confidence` label (`inferred` or `unknown`).
Facts come from data providers; inferences are marked as inferences.

### 2. Persona: who you're actually talking to

<details>
<summary><b>Example persona output</b> (click to expand)</summary>

```json
{
  "persona_summary": "Growth-stage VP Sales under pressure to scale pipeline after a Series B; values proof over promises.",
  "communication_style": {
    "tone": "semi-formal",
    "preferred_format": "data-driven",
    "message_length": "short",
    "best_approach": "Open with the hiring signal and a concrete pipeline metric."
  },
  "pain_points": ["Ramping 6 new SDRs without diluting quality", "..."],
  "likely_objections": ["We already use a sequencing tool", "..."],
  "email_dos": ["Lead with one specific number", "..."],
  "email_donts": ["Generic AI buzzwords", "..."],
  "ideal_send_time": "Tue–Thu, 8–10am local",
  "persona_score": {
    "decision_authority": 9,
    "pain_intensity": 8,
    "budget_likelihood": 7,
    "response_likelihood": 6,
    "overall_fit": 8
  }
}
```

</details>

### 3. Sending: guardrails by default

```mermaid
flowchart LR
    S[Send request] --> A{Approved?}
    A -->|no| X1[⛔ Blocked]
    A -->|yes| B{Campaign<br/>active?}
    B -->|no| X2[⛔ Blocked]
    B -->|yes| C{Unsubscribed?}
    C -->|yes| X3[⛔ Blocked]
    C -->|no| D{Emailed in<br/>last 7 days?}
    D -->|yes| X4[⛔ Blocked]
    D -->|no| E{Under daily<br/>limit?}
    E -->|no| X5[⛔ Blocked]
    E -->|yes| OK[✅ Sent + unsubscribe<br/>link + physical address]
```

Sends are serialized per user so the daily limit can't race, and `EMAIL_MODE=test` routes
every email to a test inbox until you're ready to go live.

---

## Command center

Proscout ships with a fast, dependency-free web console behind **Clerk** authentication:

- **Dashboard:** pipeline overview and active opportunities
- **Campaigns:** offers, ICPs, target titles, and signal settings
- **Signals:** buying signals waiting for your approval
- **Leads:** research dossiers, personas, fit scores, memory, sequences, and WhatsApp
- **Messages:** review, edit, approve, and send variants and follow-ups
- **Agents:** pipeline runs, the steps each agent took, and run sources (Manual, API, A2A)
- **Analytics:** activity, funnel, reply rates, and provider credit usage
- **Insights:** loss reports and loss patterns
- **Evaluation:** test cases, runs, comparisons, and judge calibration
- **Settings:** profile, notifications, integrations, playbooks, and **Developers** (API keys, webhooks, A2A)

Served at **`http://localhost:8000/app`**.

<p align="center">
  <img src="docs/assets/proscout-console.gif" alt="Proscout console tour: dashboard, leads list, a lead's research dossier and messages, campaigns, and the messages queue" width="900"/>
</p>

---

## Architecture

```mermaid
flowchart TB
    subgraph Client
        UI[Web Console<br/>HTML · CSS · JS]
        EXT[Outside apps<br/>Public API · A2A]
    end
    subgraph API["FastAPI"]
        AUTH[Clerk auth]
        KEYS[API keys<br/>scoped · rate limited]
        RT[Campaigns · Leads · Messages · Sequences<br/>Signals · Analytics · Evals · Integrations]
        ORC[Pipeline orchestrator]
        BG[Background loops<br/>scheduler · signal scans · webhook delivery]
    end
    subgraph Agents
        SW[Signal Watcher]
        LR[Lead Researcher]
        PB[Persona Builder]
        MW[Message Writer]
        FW[Follow-up Writer]
        OE[Outreach Executor]
        LA[Loss Analyzer]
    end
    subgraph Data
        PG[(PostgreSQL)]
        RD[(Redis cache)]
        VS[(Pinecone or Qdrant<br/>memory)]
    end
    subgraph External
        EN[Apollo · Prospeo<br/>Clearbit · Tavily]
        AI[OpenRouter · OpenAI<br/>Gemini · Ollama]
        EM[Resend email<br/>+ webhooks]
        IN[Slack · HubSpot<br/>Notion · Twilio]
    end

    UI --> AUTH --> RT
    EXT --> KEYS --> ORC
    RT --> ORC --> LR & PB & MW
    BG --> SW & FW
    RT --> OE & LA
    SW & LR --> EN
    LR & PB & MW & FW & LA --> AI
    OE --> EM
    LR & PB --> RD
    MW & FW --> VS
    RT --> IN
    Agents --> PG
```

### Tech stack

| Layer | Technology |
|---|---|
| API | FastAPI (async), Pydantic v2 |
| Database | PostgreSQL 16, SQLAlchemy 2 (async), Alembic |
| Cache & queue | Redis, Celery, in-process asyncio loops |
| AI | OpenRouter, OpenAI, Gemini, or Ollama (local) |
| Memory | Pinecone (cloud) or Qdrant with FastEmbed (local) |
| Enrichment | Apollo.io, Prospeo, Clearbit, Tavily |
| Email | Resend (sending + signed delivery webhooks) |
| Messaging & CRM | Twilio WhatsApp, Slack, HubSpot, Notion |
| Interop | Public REST API, signed webhooks, A2A 1.0 |
| Auth | Clerk (console), hashed API keys (Public API and A2A) |
| Frontend | Static HTML/CSS/JS, no build step |

---

## Skills for Claude Code

Don't want to run a server? Proscout's agents are also available as **standalone skills** for Claude Code and other AI agents. They use the same prompts and safety rules, need no database, and work with just built-in web search (your own API keys are optional).

```bash
cp -r skills/* ~/.claude/skills/
```

Then ask: *"Find companies showing buying intent for my product"* or *"Research acme.com and write a cold email to their VP Sales."*

Skills: `outbound-pipeline` · `generate-icp` · `find-buying-signals` · `research-lead` · `build-persona` · `write-cold-email` · `write-followup` · `analyze-lost-deal`. See [skills/README.md](skills/README.md).

---

## Quickstart

### Prerequisites
- Python 3.11+
- PostgreSQL 16 and Redis 7 (or run everything with Docker, below)
- An AI provider (OpenRouter, OpenAI or Gemini key, or Ollama running locally)
- API keys for Apollo, Prospeo, Tavily, and Clerk

### Setup

```bash
# 1. Clone and install
git clone <your-repo-url> proscout && cd proscout
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e ".[dev]"

# 2. Configure
cp .env.example .env             # then fill in your keys

# 3. Create the database schema
alembic upgrade head

# 4. Run
uvicorn main:app --reload
```

| URL | What |
|---|---|
| `http://localhost:8000/app` | Web console |
| `http://localhost:8000/docs` | Interactive API docs |
| `http://localhost:8000/healthz` | Health check |

### Run with Docker

```bash
cp .env.example .env               # fill in your keys
docker compose up --build          # web app + Celery worker + Redis, at http://localhost:8000/app
```

- **Startup:** the web container applies database migrations (`alembic upgrade head`) before it
  starts serving.
- **Health:** a health check runs on `/healthz`.
- **Secrets:** they come from `.env` at run time and are never built into the image.
- **Local Postgres:** add `--profile localdb` and set
  `DATABASE_URL=postgresql://proscout:proscout@postgres:5432/proscout`.
- **Port:** if 8000 is taken, run `PROSCOUT_PORT=8010 docker compose up`.
- **One image, two roles:**
  - `docker run --env-file .env -p 8000:8000 proscout` runs the web app.
  - `docker run --env-file .env proscout worker` runs the background worker.
  - Plain `docker run --env-file` keeps quote characters, so write values in `.env` without
    quotes. `docker compose` handles quotes.
- **Run one web container per database.** The scheduler, the signal scans, webhook delivery and the
  API rate limiter all live in that process.

### Run checks

```bash
ruff check .
pytest
```

---

## API reference

Console endpoints are prefixed with `/api/v1` and use Clerk auth. The exceptions are `/unsubscribe`, `/healthz`,
the inbound `/webhooks/*`, the Public API under `/api/public`, and A2A (`/a2a`, `/.well-known/agent-card.json`).

<details>
<summary><b>Campaigns</b></summary>

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/campaigns` | List campaigns |
| `POST` | `/campaigns` | Create a campaign |
| `GET` · `PATCH` · `DELETE` | `/campaigns/{id}` | Read, update, or delete |
| `POST` | `/campaigns/analyze-samples` | Analyze sample customer domains |
| `POST` | `/campaigns/generate-icp` | Generate an Ideal Customer Profile |
| `POST` | `/campaigns/suggest-icp` | Suggest ICP refinements |

</details>

<details>
<summary><b>Leads</b></summary>

| Method | Endpoint | Description |
|---|---|---|
| `GET` · `POST` | `/leads` | List or create leads |
| `POST` | `/leads/bulk` | Import leads from CSV |
| `POST` | `/leads/search-company` | Find a company to add |
| `POST` | `/leads/{id}/research` | Run the Lead Researcher |
| `GET` | `/leads/{id}/profile` | Get the enriched company profile |
| `POST` · `GET` | `/leads/{id}/persona` | Build or fetch the buyer persona |
| `DELETE` | `/leads/{id}/persona/cache` | Clear the cached persona |
| `GET` | `/leads/{id}/agent-runs` | View the agent audit trail |

</details>

<details>
<summary><b>Messages & sending</b></summary>

| Method | Endpoint | Description |
|---|---|---|
| `POST` | `/leads/{id}/messages/generate` | Generate 3 email variants |
| `GET` | `/leads/{id}/messages` | List a lead's messages |
| `GET` | `/messages` | List all messages |
| `POST` | `/messages/{id}/select` | Approve a variant |
| `PATCH` · `DELETE` | `/messages/{id}` | Edit or delete a draft |
| `POST` | `/messages/{id}/send` | Send (all guardrails enforced) |
| `GET` | `/email/status` | Sending mode, limits, and usage |
| `GET` · `DELETE` | `/suppressions` | Manage the suppression list |
| `GET` · `POST` | `/unsubscribe` | Public one-click unsubscribe |

</details>

<details>
<summary><b>Pipeline, signals & sequences</b></summary>

| Method | Endpoint | Description |
|---|---|---|
| `GET` · `POST` | `/leads/{id}/pipeline/plan` · `/leads/{id}/pipeline/run` | Preview or start a pipeline run |
| `GET` | `/pipeline/runs` · `/pipeline/runs/{id}` · `/pipeline/runs/{id}/messages` | Runs, status, and agent messages |
| `POST` | `/pipeline/runs/{id}/cancel` | Cancel a run |
| `GET` | `/pipeline/graph` · `/pipeline/budget` | Pipeline graph and daily budget |
| `POST` | `/campaigns/{id}/signals/scan` | Scan for buying signals |
| `GET` · `PUT` | `/campaigns/{id}/signal-settings` | Signal settings per campaign |
| `GET` | `/signals` | Signals waiting for review |
| `POST` | `/signals/{id}/approve` · `/dismiss` · `/restore` | Act on a signal |
| `GET` | `/leads/{id}/sequence` · `/followups` | Sequence state and due follow-ups |
| `POST` | `/messages/{id}/approve` · `/skip` · `/regenerate-followup` | Act on a follow-up draft |
| `POST` | `/leads/{id}/outcome` | Record replied, meeting booked, or lost |

</details>

<details>
<summary><b>Memory, analytics, insights & evaluation</b></summary>

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/leads/{id}/memory` · `/memory/search` | A lead's history; search by meaning |
| `POST` | `/leads/{id}/replies` | Log a reply |
| `GET` | `/analytics/activity` · `/analytics/agent-status` | Dashboards |
| `POST` · `GET` | `/leads/{id}/loss-analysis` · `/leads/{id}/loss-report` | Analyze a lost lead |
| `GET` | `/loss-reports` · `/insights/losses` | Loss reports and patterns |
| `POST` · `GET` | `/evals/runs` | Start or list evaluation runs |
| `GET` | `/evals/compare` · `/evals/overview` | Compare runs; suite overview |
| `GET` · `POST` | `/evals/calibration/queue` · `/evals/calibration/ratings` | Human calibration of the judge |
| `GET` · `POST` | `/lessons` | Writing lessons; approved ones are added to the writer's playbook |

</details>

<details>
<summary><b>Integrations & webhooks in</b></summary>

| Method | Endpoint | Description |
|---|---|---|
| `GET` · `PUT` · `DELETE` | `/integrations/slack` · `/hubspot` · `/notion` · `/whatsapp` | Connect or disconnect |
| `POST` | `/leads/{id}/hubspot/sync` | Log a lead to HubSpot |
| `GET` · `POST` | `/playbooks` | Notion playbooks |
| `POST` | `/leads/{id}/whatsapp/consent` · `/suggest` · `/send` | Consent-based WhatsApp |
| `POST` | `/webhooks/resend` | Resend delivery events (signed) |
| `POST` | `/webhooks/twilio/whatsapp` · `/status` | Twilio inbound and status (signed) |

</details>

<details>
<summary><b>Public API, outbound webhooks & A2A</b></summary>

Create a key in **Settings → Developers**. Send it as `Authorization: Bearer psk_...` or `X-API-Key`.
Keys are stored as SHA-256 hashes, shown once, scoped, rate limited, and revocable at once.
No public endpoint sends, approves, or deletes, and none returns email addresses or phone numbers.

| Method | Endpoint (under `/api/public`) | Scope |
|---|---|---|
| `GET` | `/v1/me` · `/v1/campaigns` | any |
| `POST` · `GET` | `/v1/leads` · `/v1/leads/{id}` | `leads:write` · `leads:read` |
| `POST` | `/v1/leads/{id}/pipeline` | `pipeline:run` |
| `GET` | `/v1/pipeline/runs/{id}` | `pipeline:run` |
| `GET` | `/v1/leads/{id}/drafts` | `drafts:read` |

Interactive docs: `/api/public/docs`. Full guide: [docs/public-api.md](docs/public-api.md).

**Outbound webhooks** cover 12 event types (email sent, replies, outcomes, pipeline results, signals, and more). They are
signed with `X-Proscout-Signature: t=...,v1=<HMAC-SHA256>` and retried with backoff. Endpoints that
keep failing are switched off, and private or internal addresses are rejected.

**A2A 1.0:** the agent card is at `/.well-known/agent-card.json` and JSON-RPC at `POST /a2a`
(`SendMessage`, `GetTask`, `CancelTask`; scope `a2a:invoke`). Try it with
`python scripts/a2a_demo_client.py --base-url http://localhost:8000 --key psk_... --domain example.com`.

</details>

Full schemas are available at `/docs` (OpenAPI).

---

## Configuration

All settings live in `.env`. See [`.env.example`](.env.example) for the full list.

| Variable | Purpose |
|---|---|
| `DATABASE_URL` | PostgreSQL connection string |
| `REDIS_URL` | Redis cache for research and personas |
| `MEMORY_STORE` | `pinecone` or `qdrant`; blank picks whichever is configured |
| `PINECONE_API_KEY` | Memory search by meaning in the cloud ([setup](docs/memory.md)) |
| `QDRANT_PATH` or `QDRANT_URL` · `QDRANT_API_KEY` | The same with Qdrant: embedded, local Docker, or Qdrant Cloud ([setup](docs/memory.md)) |
| `CLERK_PUBLISHABLE_KEY` · `CLERK_SECRET_KEY` | Authentication |
| `LLM_PROVIDER` | `openrouter`, `openai`, `gemini` or `ollama`; blank uses the first one set up |
| `OPENROUTER_API_KEY` · `OPENROUTER_MODEL` | OpenRouter key and model |
| `OPENAI_API_KEY` · `OPENAI_MODEL` | OpenAI key and model |
| `GEMINI_API_KEY` · `GEMINI_MODEL` | Google Gemini key and model |
| `OLLAMA_MODEL` · `OLLAMA_BASE_URL` | Local model, no key |
| `APOLLO_API_KEY` · `PROSPEO_API_KEY` · `TAVILY_API_KEY` | Enrichment and signals |
| `RESEND_API_KEY` · `EMAIL_FROM` · `REPLY_TO_EMAIL` | Email delivery |
| `EMAIL_MODE` | `test` (default) routes to `TEST_EMAIL_RECIPIENT`; `live` sends for real |
| `DAILY_SEND_LIMIT` | Max sends per user per day |
| `LOSS_ANALYSIS_AUTO` · `LOSS_ANALYSIS_DAILY_CAP` · `LOSS_STALE_DAYS` | Loss reports: automatic on a lost lead, daily limit, and when a silent lead counts as gone cold |
| `ANALYTICS_TZ` · `APOLLO_MONTHLY_CREDITS` · `PROSPEO_MONTHLY_CREDITS` · `TAVILY_MONTHLY_CREDITS` · `LLM_COST_PER_1M_TOKENS_USD` | Analytics: time zone for daily charts, monthly credit limits (blank = unknown, no limit bar), and an optional AI cost per 1M tokens (blank = no cost shown) |
| `SENDER_NAME` · `PHYSICAL_ADDRESS` | Sign-off and CAN-SPAM footer |
| `APP_BASE_URL` · `UNSUBSCRIBE_SECRET` | Public base URL (unsubscribe links, agent card, webhook docs) and link signing |
| `ENVIRONMENT` | `development` enables `/api/v1/dev/*` helpers; set `production` when deployed |
| `RESEND_WEBHOOK_SECRET` | Verifies Resend delivery events |
| `SCHEDULER_ENABLED` · `SCHEDULER_INTERVAL_SECONDS` · `FOLLOWUP_SCHEDULE_DAYS` | Follow-up drafting schedule |
| `SIGNAL_AUTOSCAN_ENABLED` · `SIGNAL_SCAN_INTERVAL_HOURS` · `SIGNAL_DAILY_QUERY_CAP` · `SIGNAL_MIN_FIT` | Signal Watcher schedule and budget |
| `PIPELINE_DAILY_RUN_CAP` · `PIPELINE_MAX_CONCURRENT` | Pipeline limits per user |
| `HUBSPOT_UI_DOMAIN` · `NOTION_API_VERSION` | HubSpot links and Notion API version (tokens are entered in Settings) |
| `EVAL_JUDGE_MODEL` · `EVAL_DAILY_RUN_CAP` · `EVAL_MAX_WRITER_CASES` · `EVAL_CONCURRENCY` | Evaluation judge and limits |
| `WHATSAPP_MODE` · `WHATSAPP_TEST_NUMBERS` · `WHATSAPP_DAILY_SEND_CAP` | `dry_run`, `sandbox`, or `live`; Twilio credentials are entered in Settings |
| `SLACK_CLIENT_ID` · `HUBSPOT_CLIENT_ID` · `NOTION_CLIENT_ID` (+ `_CLIENT_SECRET`) · `OAUTH_STATE_SECRET` | One-click **Connect with Slack / HubSpot / Notion** (OAuth sign-in). Blank = paste a token instead ([setup](docs/integrations.md#one-click-connect-sign-in-instead-of-pasting-keys)) |
| `PUBLIC_API_RATE_LIMIT_PER_MIN` · `WEBHOOK_MAX_ENDPOINTS` · `WEBHOOK_DELIVERY_ENABLED` | Public API rate limit and outbound webhooks |

---

## Project structure

```text
proscout/
├── agents/            # Researcher, Persona, Writers, Executor, Signal Watcher, Loss Analyzer
├── api/               # FastAPI routers, incl. public_api (sub-app), a2a, developers, webhooks
├── orchestrator/      # Pipeline runner and nodes
├── services/          # Sequences, signals, memory, notifier, webhooks, API keys, A2A adapter
├── integrations/      # LLM, Resend, Slack, HubSpot, Notion, Twilio, Pinecone, Qdrant clients
├── evaluation/        # Eval suites, judge, metrics, lessons
├── database/          # SQLAlchemy models and connection
├── schemas/           # Pydantic request/response models
├── alembic/           # Database migrations
├── frontend/          # Web console (no build step)
├── skills/            # Standalone Claude Code skills (no server needed)
├── scripts/           # a2a_demo_client.py and helpers
├── workers/           # Celery background tasks
├── tests/             # Unit tests
├── docs/              # Architecture, agents, integrations, evaluation, memory, public API
└── main.py            # Application entrypoint
```

---

## Roadmap

- [x] AI-generated ICPs from sample customers
- [x] Waterfall lead enrichment with caching
- [x] Psychographic buyer personas
- [x] Evidence-grounded email variants
- [x] Approval-gated, compliant email sending
- [x] Automated buying-signal watcher (hiring, funding, leadership news)
- [x] Pipeline orchestration with human-in-the-loop pauses
- [x] Follow-up sequences with delivery and reply tracking
- [x] Conversation memory (Pinecone or local Qdrant)
- [x] Slack, HubSpot, and Notion integrations
- [x] Lost-deal analysis with cited reasons
- [x] Analytics dashboards and an evaluation framework
- [x] Consent-based WhatsApp via Twilio
- [x] Public API, signed webhooks, and an A2A 1.0 server
- [ ] Go-live checklist, sending warm-up, and a pause-all switch
- [ ] Production deployment and encrypted integration tokens
- [ ] Salesforce and Pipedrive sync
- [ ] Calendar booking (Cal.com, Calendly)

See [`docs/`](docs/) for [architecture](docs/architecture.md), [agents](docs/agents.md), [integrations](docs/integrations.md), [evaluation](docs/evaluation.md), [memory](docs/memory.md), and the [public API](docs/public-api.md).

---

## Contributing

Contributions are welcome. Open an issue to discuss a feature or integration, then submit a PR.
Please run `ruff check .` and `pytest` before submitting.

## License

Released under the [MIT License](LICENSE).

<div align="center">
<br/>
<sub>Built for revenue teams who'd rather have conversations than do research.</sub>
</div>
