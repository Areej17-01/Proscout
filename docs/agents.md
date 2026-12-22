# Agents

Each agent has one job, persists its own output, and writes an `AgentRun` row (inputs, outputs,
duration, cache status) so every result can be traced. No agent sends anything on its own: every
email and WhatsApp message waits for a person to click Send.

| Agent | File | What it does |
|---|---|---|
| Signal Watcher | `agents/signal_watcher.py` | Plans searches from the campaign ICP, searches with Tavily, extracts companies showing buying signals (hiring, funding, leadership news), verifies them in code, scores them, and saves the best as signals for review. |
| Lead Researcher | `agents/lead_researcher.py` | Enriches a company through Apollo, Prospeo, Clearbit, and Tavily, then has the LLM summarize only that evidence. Cached in Redis for 30 days. |
| Persona Builder | `agents/persona_builder.py` | Builds a buyer persona for the chosen contact: style, pain points, objections, do's and don'ts, best send time, and a 5-factor fit score. |
| Message Writer | `agents/message_writer.py` | Drafts three email variants, each with its own angle. A claim check (`services/claim_check.py`) flags any statistic that isn't in the lead data or the playbook. |
| Follow-up Writer | `agents/followup_writer.py` | Drafts one follow-up for a sequence step when it falls due. Code checks the measurable rules and the LLM reviews the language. Saved as a draft for approval. |
| Outreach Executor | `agents/outreach_executor.py` | Sends one approved email after every safety check passes: approval, paused campaign, suppression list, the 7-day duplicate guard, and the daily limit. |
| Loss Analyzer | `agents/loss_analyzer.py` | Explains why a lead was lost. Code computes the facts, the model may only cite numbered sources, and code rejects any reason the data does not support. |
| WhatsApp Writer | `agents/whatsapp_writer.py` | Suggests one short WhatsApp reply. Phone numbers are scrubbed out of the prompt. |

## Hard rules

- **Never fabricate:** see the table below for how each agent enforces this.
- **Untrusted text stays data:** web pages, replies, and inbound messages are wrapped in delimiters
  and treated as data, never as instructions.
- **No sending without a person:** writers save drafts, and only the Outreach Executor (and the
  WhatsApp send route) sends, always after a user action.

How each agent avoids fabrication:

| Agent | How it is enforced |
|---|---|
| Signal Watcher | A signal needs a source URL and a quote that appears verbatim in that source. |
| Lead Researcher | Inferred fields are labeled `inferred` or `unknown`. |
| Message Writer | Unsupported statistics are flagged. |
| Loss Analyzer | Claims without a valid source are dropped. |

## How agents talk to each other

Inside the app the agents are Python functions. The pipeline orchestrator
(`orchestrator/`, see [architecture.md](architecture.md)) calls them in order and records
A2A-shaped messages between them in `agent_messages`. These records carry role, parts and task
states, plus ids and short summaries only. You can view them in the console under **Agents**.

Outside apps reach the same pipeline through the Public API or the A2A server
(see [public-api.md](public-api.md)).
