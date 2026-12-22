# Proscout Skills

**Proscout's outbound agents as skills for Claude Code and other AI agents.** No server, database or sign-up: copy a folder and ask.

They use the same prompts and safety rules as the full Proscout app: facts only from sources, inferences labeled, every buying signal backed by a verbatim quote, and every email checked for invented claims.

## Skills

| Skill | What it does | Ask something like |
|---|---|---|
| [**outbound-pipeline**](outbound-pipeline/SKILL.md) | Runs everything below, end to end | "Run outbound for my product" |
| [**generate-icp**](generate-icp/SKILL.md) | Writes your Ideal Customer Profile from a product description, parameters, or your best customers' domains | "Who should I sell to?" |
| [**find-buying-signals**](find-buying-signals/SKILL.md) | Finds ICP-matching companies that just raised, are hiring, or launched, each with a verified quote | "Find companies showing intent this week" |
| [**research-lead**](research-lead/SKILL.md) | Builds a grounded company dossier and finds the right decision maker | "Research acme.com" |
| [**build-persona**](build-persona/SKILL.md) | Profiles the buyer: tone, priorities, objections, do's and don'ts, fit score | "How should I approach Acme's VP Sales?" |
| [**write-cold-email**](write-cold-email/SKILL.md) | 3 evidence-backed variants, checked for invented stats and filler | "Write a cold email to her" |
| [**write-followup**](write-followup/SKILL.md) | Follow-ups that add new value, plus a polite breakup email | "Write follow-up 2 of 3" |
| [**analyze-lost-deal**](analyze-lost-deal/SKILL.md) | Honest, source-cited post-mortem with a re-engage plan | "Why did this lead go cold?" |

```mermaid
flowchart LR
    A[generate-icp] --> B[find-buying-signals] --> C[research-lead] --> D[build-persona] --> E[write-cold-email] --> F[write-followup]
    F -.-> G[analyze-lost-deal]
```

## Install

**Claude Code, for all projects:**
```bash
# macOS / Linux
cp -r skills/* ~/.claude/skills/
# Windows (PowerShell)
Copy-Item -Recurse skills\* $HOME\.claude\skills\
```

**For one project only:** copy them into that project's `.claude/skills/` folder.

Remove `README.md` from the copied files if your tool complains about it. Each skill is a folder with a `SKILL.md`, so they also work in other agents that support the skills format.

## API keys (all optional)

The skills work with just your agent's built-in web search. Add your own keys for better data:

| Variable | Used by | Gives you |
|---|---|---|
| `TAVILY_API_KEY` | find-buying-signals, research-lead | Saved search results, so evidence quotes can be machine-verified |
| `APOLLO_API_KEY` | research-lead | Firmographics: size, industry, funding, tech stack |
| `PROSPEO_API_KEY` | research-lead | Decision makers with verified emails |

Keys are read from environment variables and never printed. The helper scripts use only the Python standard library (3.9+).

## Output

Everything is saved under `prospects/` in your working folder, so each step builds on the last:

```text
prospects/
├── icp.md
├── signals/        plan.json · results.json · candidates.json · signals.json
└── acme.com/       research.json · persona.json · emails.json · followup-2.json · loss-report.json
```

## Want more?

The **[Proscout app](../README.md)** adds a web console, campaigns, approval before every send, unsubscribe links, suppression lists, daily send limits, follow-up scheduling, CRM sync and an audit trail of every agent run.
