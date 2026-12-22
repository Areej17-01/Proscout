# Proscout - Full Project Blueprint

## One-Line Description

Proscout is an autonomous, multi-agent GTM intelligence system that detects buying signals, researches and enriches leads, builds psychographic personas, writes personalized multi-channel outreach, executes and follows up across email and WhatsApp, and learns from every outcome without human intervention.

## Full Description

Proscout is an open-source multi-agent AI system that automates the outbound sales pipeline from signal detection to closed deal using specialized agents that communicate with each other, share memory, and learn over time.

Most outbound tools are glorified mail merge. Proscout starts upstream by monitoring the web for buying signals before a lead knows they need you. It researches each company, builds a psychographic profile of the decision maker, writes outreach that reads like it came from a strong sales rep, executes across email and WhatsApp, follows up based on engagement signals, logs everything to HubSpot, and analyzes lost deals so the system gets smarter.

Every agent has one job. Every agent talks to the others through an A2A message bus. A three-layer memory system made of Redis, Pinecone or Qdrant, and PostgreSQL lets the system avoid repeat work, remember conversations, and improve with every interaction.

Built on FastAPI, LangGraph, LangChain, Celery, Redis, Pinecone or Qdrant, PostgreSQL, Docker, and LangSmith.

## Frontend Experience

The first interface is an animated Proscout authentication gate. After sign-in or sign-up, users enter the Proscout command center: a focused operations console for monitoring autonomous outbound runs.

Tagline:

```text
Turn buyer movement into booked conversations.
```

Auth gate UI surfaces:

- Full-screen animated market intelligence scene behind a Clerk sign-in/sign-up panel.
- Clear tagline and authenticated path into the command center.
- Signal-to-send explanation.
- Agent mesh explanation.
- Memory and learning-loop explanation.

Console UI surfaces:

- Real left navigation across Dashboard, Signals, Agents, Outreach, Memory, and Settings.
- Live A2A run trace with animated agent progression.
- Signal detail panel with intent score, source breakdown, and routing context.
- Lead dossier with persona style, likely objection, channel decision, and pain tags.
- Message writer panel with direct, question-led, and value-led variants.
- Follow-up scheduler timeline.
- Memory and learning metrics for pattern feedback.
- Active opportunity queue with signal, persona, channel, status, and score.

The frontend is dependency-free static HTML, CSS, and JavaScript in `frontend/`, and is served by FastAPI at `/app`.

## The Problem It Solves

Sales reps spend too much time on research, data entry, generic writing, and missed follow-ups. Proscout automates the repetitive work so humans only touch conversations that matter.

- Lead research that takes 20 to 40 minutes can be enriched and cached in seconds.
- Personalized outreach can be generated as 3 variants with 2 A/B subject lines in one workflow.
- Follow-up consistency becomes automatic.
- Cross-channel coordination between email and WhatsApp becomes native.
- Lost-deal analysis becomes part of the system's learning loop.

## Agent System

### 1. Signal Watcher Agent

Monitors job postings, company news, competitor reviews, tech stack changes, and company updates. Outputs structured signal objects with company, signal type, strength, trigger reason, detection time, and trace ID.

### 2. Lead Researcher Agent

Checks Redis cache, enriches company and contact data through Apollo.io and Clearbit, verifies email addresses with Hunter.io, scrapes company positioning language, and checks HubSpot for duplicates.

### 3. Persona Builder Agent

Builds psychographic profiles of decision makers using public professional signals, role context, company stage, likely objections, likely pain points, and channel preference.

### 4. Channel Router

Routes actions to email or WhatsApp based on region, company size, relationship state, persona preference, and campaign rules. Lives in `proscout/orchestrator/channel_router.py`.

### 5. Message Writer Agent

Writes channel-specific outreach using lead profile, persona profile, routing decision, conversation memory, and campaign playbooks from Notion. Produces direct, question-based, and value-led variants.

### 6. Outreach Executor Agent

Sends email through Gmail or Outlook and WhatsApp messages through Twilio or 360dialog. Emits send receipts, logs events to HubSpot, and posts pipeline alerts to Slack.

### 7. Follow-up Scheduler Agent

Manages timed follow-up sequences through Celery and applies event-driven overrides for opens, clicks, replies, and Calendly bookings.

Default sequence:

```text
Day 0:  Email - Variant A
Day 3:  No reply -> Email - Variant B
Day 6:  No reply -> WhatsApp check-in
Day 10: No reply -> Email final breakup
Day 14: No reply -> Mark as nurture
```

### 8. Conversation Memory Agent

Stores every inbound and outbound interaction in Pinecone (or Qdrant locally) with metadata. Retrieves unified cross-channel context by lead ID so email and WhatsApp become one conversation history.

### 9. Lost Deal Analyzer Agent

Runs when a lead is marked Not interested or unsubscribes, and on demand. Code computes the facts from PostgreSQL, the model interprets numbered sources and must cite them, and code rejects reasons the data does not support. Loss patterns are plain counts, and a report can be sent to Notion. Planned: HubSpot closed-lost triggers and call transcripts.

### 10. CRM Logger Agent

Keeps HubSpot clean by batching updates, creating and updating contacts and deals, logging activities, and syncing enrichment changes.

## A2A Communication Flow

```text
Signal Watcher
  -> Lead Researcher
  -> Persona Builder
  -> Channel Router
  -> Message Writer
  -> Outreach Executor
       -> CRM Logger
       -> Follow-up Scheduler
       -> Conversation Memory

Conversation Memory -> Message Writer
Follow-up Scheduler -> Outreach Executor
HubSpot Closed Lost -> Lost Deal Analyzer -> Pattern Store -> Message Writer
```

Messages are JSON payloads:

```json
{
  "source_agent": "signal_watcher",
  "target_agent": "lead_researcher",
  "event_type": "signal.detected",
  "payload": {},
  "timestamp": "2026-05-30T00:00:00Z",
  "trace_id": "trace_123"
}
```

## Memory Architecture

### Layer 1 - Entity Cache: Redis

- Stores lead profiles, persona profiles, enrichment data, and signal scores.
- TTLs: lead profiles 30 days, persona profiles 7 days, signal scores 24 hours.
- Example keys: `lead:{company_domain}:profile`, `lead:{contact_id}:persona`.

### Layer 2 - Conversation Memory: Pinecone or Qdrant

- Stores every message sent and received with metadata.
- Uses Pinecone's hosted embedding model, or FastEmbed on your machine with Qdrant. No embedding key is needed.
- Retrieves by semantic search filtered by `lead_id`.
- Unifies email and WhatsApp history in one index.

### Layer 3 - Pattern Store: PostgreSQL

- Stores structured outcomes, deal results, loss reasons, conversion rates, persona outcomes, and message performance.
- Feeds batch pattern analysis back into Message Writer prompt context.

## Integration Map

| Integration | Agent(s) | Purpose |
| --- | --- | --- |
| Apollo.io | Lead Researcher | Firmographic and contact data |
| Clearbit | Lead Researcher | Additional enrichment |
| Hunter.io | Lead Researcher | Email verification |
| HubSpot | CRM Logger, Lead Researcher, Follow-up Scheduler | CRM sync and duplicate checks |
| Gmail | Outreach Executor | Email sending |
| Outlook | Outreach Executor | Alternative email sending |
| Twilio WhatsApp | Outreach Executor, Follow-up Scheduler | WhatsApp outreach |
| 360dialog | Outreach Executor | WhatsApp alternative |
| Slack | Outreach Executor, Follow-up Scheduler | Team alerts |
| Notion | Message Writer, Lost Deal Analyzer | Playbooks and loss reports |
| Calendly | Follow-up Scheduler | Meeting booking detection |
| Fireflies.ai | Lost Deal Analyzer | Call transcript retrieval |
| Google News RSS / NewsAPI | Signal Watcher | Company news signals |
| LinkedIn Jobs | Signal Watcher | Hiring signals |
| BuiltWith | Signal Watcher, Lead Researcher | Tech stack detection |
| Zapier Webhooks | Orchestrator | Custom triggers |
| LangSmith | Orchestrator | Agent tracing |

## Tech Stack

| Layer | Technology | Reason |
| --- | --- | --- |
| API | FastAPI | Async webhook and API surface |
| Agent orchestration | LangGraph | Stateful graph, conditional edges, checkpointing |
| LLM framework | LangChain | Tool calling, prompt management, retrieval chains |
| Reasoning LLM | Claude Sonnet | Persona building and message writing |
| Routing LLM | Claude Haiku | Fast classification and cost control |
| Cache and bus | Redis | Entity cache, A2A bus, Celery broker |
| Vector DB | Pinecone (cloud) or Qdrant (local) | Conversation memory with metadata filtering |
| Relational DB | PostgreSQL | Pattern store and structured outcomes |
| Workers | Celery | Background execution and scheduled follow-ups |
| Embeddings | OpenAI text-embedding-3-small | Cost-efficient conversation retrieval |
| Observability | LangSmith | Tracing across agent runs |
| Containerization | Docker Compose | Local development stack |

## Repository Structure

```text
proscout/
  agents/
  api/
  core/
  database/
  evaluation/
  integrations/
  memory/
  orchestrator/
  workers/
docs/
scripts/
tests/
.env.example
docker-compose.yml
Dockerfile
pyproject.toml
README.md
PROJECT.md
LICENSE
```

## Recommended Build Order

1. Memory Manager: Redis, Pinecone or Qdrant, and PostgreSQL interfaces.
2. Lead Researcher and CRM Logger.
3. Persona Builder and Message Writer.
4. Outreach Executor with email first, then WhatsApp.
5. A2A Message Bus.
6. LangGraph graph and shared state.
7. Signal Watcher.
8. Follow-up Scheduler with Celery.
9. Lost Deal Analyzer and pattern analysis.
10. Evaluation framework and benchmark datasets.

## Resume and README Numbers

- 10 specialized agents communicating through A2A.
- 16+ external integrations.
- 3-layer memory system: Redis, Pinecone or Qdrant, PostgreSQL.
- 2 outreach channels: email and WhatsApp.
- LangGraph orchestration with conditional edges and checkpointing.
- LangSmith observability for every agent run.
- Evaluation framework with golden datasets for message quality and persona accuracy.
