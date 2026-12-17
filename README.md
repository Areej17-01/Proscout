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

[Features](#features) · [How it works](#how-it-works) · [Quickstart](#quickstart) · [API](#api-reference) · [Configuration](#configuration) · [Roadmap](#roadmap)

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
</table>

---

## How it works

```mermaid
flowchart LR
    A([🎯 Campaign<br/>+ AI ICP]) --> B([📥 Leads<br/>manual · CSV · search])
    B --> C([🔎 Lead Researcher])
    C --> D([🧠 Persona Builder])
    D --> E([✍️ Message Writer<br/>3 variants])
    E --> F{👤 Human<br/>approval}
    F -->|approved| G([🛡️ Outreach Executor])
    G --> H([📨 Inbox])

    style A fill:#EEF2FF,stroke:#6366F1,color:#1E1B4B
    style C fill:#ECFEFF,stroke:#06B6D4,color:#083344
    style D fill:#F5F3FF,stroke:#8B5CF6,color:#2E1065
    style E fill:#FDF4FF,stroke:#D946EF,color:#4A044E
    style F fill:#FFFBEB,stroke:#F59E0B,color:#451A03
    style G fill:#F0FDF4,stroke:#22C55E,color:#052E16
```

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
- **Campaigns:** offers, ICPs, and target titles
- **Leads:** research dossiers, personas, and fit scores
- **Outreach:** review, edit, approve, and send variants
- **Settings:** sending status, limits, and suppression list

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
    end
    subgraph API["FastAPI"]
        AUTH[Clerk auth]
        RT[Campaigns · Leads · Messages<br/>Suppressions · Unsubscribe]
    end
    subgraph Agents
        LR[Lead Researcher]
        PB[Persona Builder]
        MW[Message Writer]
        OE[Outreach Executor]
    end
    subgraph Data
        PG[(PostgreSQL)]
        RD[(Redis cache)]
    end
    subgraph External
        EN[Apollo · Prospeo<br/>Clearbit · Tavily]
        AI[OpenRouter · OpenAI<br/>Gemini · Ollama]
        EM[Resend email]
    end

    UI --> AUTH --> RT
    RT --> LR & PB & MW & OE
    LR --> EN & AI
    PB --> AI
    MW --> AI
    OE --> EM
    LR & PB --> RD
    Agents --> PG
```

### Tech stack

| Layer | Technology |
|---|---|
| API | FastAPI (async), Pydantic v2 |
| Database | PostgreSQL 16, SQLAlchemy 2 (async), Alembic |
| Cache & queue | Redis, Celery |
| AI | OpenRouter, OpenAI, Gemini, or Ollama (local) |
| Enrichment | Apollo.io, Prospeo, Clearbit, Tavily |
| Email | Resend |
| Auth | Clerk |
| Frontend | Static HTML/CSS/JS, no build step |

---

## Quickstart

### Prerequisites
- Python 3.11+
- PostgreSQL 16 and Redis 7 (or `docker compose up redis postgres`)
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

### Run checks

```bash
ruff check .
pytest
```

---

## API reference

All endpoints are prefixed with `/api/v1` except `/unsubscribe` and `/healthz`.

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
| `SENDER_NAME` · `PHYSICAL_ADDRESS` | Sign-off and CAN-SPAM footer |
| `APP_BASE_URL` · `UNSUBSCRIBE_SECRET` | Signed unsubscribe links |

---

## Project structure

```text
proscout/
├── agents/            # Lead Researcher, Persona Builder, Message Writer, Outreach Executor
├── api/               # FastAPI routers: campaigns, leads, messages, unsubscribe
├── database/          # SQLAlchemy models and connection
├── schemas/           # Pydantic request/response models
├── alembic/           # Database migrations
├── frontend/          # Web console (no build step)
├── workers/           # Celery background tasks
├── tests/             # Unit tests
├── docs/              # Architecture, agents, integrations, evaluation
└── main.py            # Application entrypoint
```

---

## Roadmap

- [x] AI-generated ICPs from sample customers
- [x] Waterfall lead enrichment with caching
- [x] Psychographic buyer personas
- [x] Evidence-grounded email variants
- [x] Approval-gated, compliant email sending
- [ ] Automated buying-signal watcher (hiring, funding, tech changes)
- [ ] Follow-up sequences with engagement triggers
- [ ] HubSpot, Salesforce, and Pipedrive sync
- [ ] Calendar booking (Cal.com, Calendly)
- [ ] Simulated-buyer scoring before send
- [ ] Learning loop from closed-lost deals

See [`docs/`](docs/) for architecture and design notes.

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
