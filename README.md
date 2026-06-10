# Proscout

> Autonomous multi-agent GTM intelligence system.
> Signal to closed deal. No human required.

![Python](https://img.shields.io/badge/Python-3.11%2B-blue)
![FastAPI](https://img.shields.io/badge/FastAPI-async-green)
![LangGraph](https://img.shields.io/badge/LangGraph-orchestration-purple)
![License](https://img.shields.io/badge/License-MIT-black)

Proscout is an open-source multi-agent AI system for outbound sales automation. It detects buying signals, researches and enriches leads, builds psychographic personas, writes personalized multi-channel outreach, executes follow-ups across email and WhatsApp, logs activity to HubSpot, and learns from every outcome.

This is a scaffolded boilerplate. The API, package layout, data models, worker entrypoints, integration adapters, and docs are ready for implementation.

## Frontend

Proscout includes an animated authentication gate plus a protected command-center UI with the tagline "Turn buyer movement into booked conversations." Signed-out users see sign-in/sign-up first; signed-in users enter the console with Dashboard, Signals, Agents, Outreach, Memory, and Settings.

Open it through FastAPI:

```text
http://localhost:8000/app
```

Or open [frontend/index.html](frontend/index.html) directly for the auth gate. The protected console is [frontend/console.html](frontend/console.html).

Clerk auth controls are wired into both pages. When served through FastAPI, the frontend reads only the Clerk Publishable Key from `GET /api/v1/auth/config`; the secret key remains server-side.

## What It Does

- Watches for buying signals such as hiring, funding, competitor dissatisfaction, tech stack changes, and company announcements.
- Enriches companies and decision makers with firmographics, contacts, verified emails, and CRM duplicate checks.
- Builds persona profiles with pain points, likely objections, communication style, and preferred channel.
- Routes outreach to email or WhatsApp based on region, company size, relationship state, and persona preference.
- Writes channel-specific message variants with subject-line A/B tests and anti-generic prompt rules.
- Sends outreach, schedules follow-ups, logs to HubSpot, and alerts the team in Slack.
- Stores cross-channel conversation memory and analyzes lost deals to improve future messaging.

## Why It Is Different

Apollo gives you contacts. Clay enriches them. Outreach sends emails.

Proscout is designed to do the whole GTM workflow autonomously: it starts from buying signals instead of static lists, unifies email and WhatsApp memory per lead, learns from closed-lost deals, and feeds those patterns back into future message writing.

## Architecture

```mermaid
flowchart TD
    A[Signal Watcher] --> B[Lead Researcher]
    B --> C[Persona Builder]
    C --> D[Channel Router]
    D --> E[Message Writer]
    E --> F[Outreach Executor]
    F --> G[Follow-up Scheduler]
    F --> H[CRM Logger]
    F --> I[Conversation Memory]
    I --> E
    G --> F
    H --> J[Lost Deal Analyzer]
    J --> K[Pattern Store]
    K --> E
```

## Agent Pipeline

- Signal Watcher: monitors job posts, news, reviews, tech changes, and company updates.
- Lead Researcher: enriches companies and contacts, checks cache, verifies emails, and avoids duplicate CRM records.
- Persona Builder: creates decision-maker profiles from public signals and role/company context.
- Channel Router: selects email or WhatsApp and records the routing rationale.
- Message Writer: creates personalized outreach variants for the selected channel.
- Outreach Executor: sends messages and emits send receipts.
- Follow-up Scheduler: manages timed follow-ups and event-driven overrides.
- Conversation Memory: stores and retrieves unified cross-channel lead context.
- Lost Deal Analyzer: converts closed-lost deals into structured learning reports.
- CRM Logger: keeps HubSpot activity, contacts, and deals synchronized.

## Target Metrics

- Cache hit rate: above 60% for active campaigns.
- Time from signal to draft: under 60 seconds.
- Time from signal to send: under 3 minutes with auto-send enabled.
- Message variants per lead: 3 body variants plus 2 email subject lines.
- Outcome tracking: conversion rate by persona, channel, industry, company size, and message variant.

## Quickstart

1. Copy the environment template:

```bash
cp .env.example .env
```

2. Start the local stack:

```bash
docker compose up --build
```

3. Open the API:

```text
http://localhost:8000/docs
```

Useful endpoints:

- `GET /healthz`
- `GET /api/v1/campaigns`
- `GET /api/v1/leads`
- `GET /api/v1/analytics/summary`

## Local Development

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -e ".[dev]"
uvicorn proscout.api.main:app --reload
```

Run checks:

```bash
ruff check .
pytest
```

## Integration Setup

Add credentials to `.env` as each adapter is implemented:

- CRM: HubSpot
- Outreach: Gmail, Outlook, Twilio WhatsApp Business API, 360dialog
- Enrichment: Apollo.io, Clearbit, Hunter.io, BuiltWith
- Productivity: Notion, Slack
- Scheduling and calls: Calendly, Fireflies.ai
- Signals: Google News RSS, NewsAPI, LinkedIn Jobs
- Automation: Zapier webhooks
- Observability: LangSmith

## Evaluation Framework

The `evaluation/` package is reserved for message quality scoring, persona accuracy checks, pipeline benchmarks, cache metrics, and golden datasets. The goal is to make Proscout measurable, not just impressive in a demo.

## Roadmap

- Implement Redis-backed A2A message bus.
- Build Lead Researcher and CRM Logger first.
- Add Persona Builder and Message Writer prompts.
- Ship email execution before WhatsApp execution.
- Wire the LangGraph state machine.
- Add signal watchers and Celery follow-up scheduling.
- Implement lost-deal analysis and pattern feedback.
- Publish evaluation datasets and benchmark reports.

## License

MIT. See [LICENSE](LICENSE).
