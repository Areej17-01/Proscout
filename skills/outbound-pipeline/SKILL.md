---
name: outbound-pipeline
description: Run the full Proscout outbound workflow end to end - define the ICP, find companies with fresh buying signals, research them, profile the decision maker, and write evidence-backed cold emails and follow-ups. Use when the user wants a complete outbound campaign, a batch of ready-to-send emails for new prospects, or asks to "do outbound", "find leads and write emails", or "run Proscout".
---

# Outbound pipeline

This chains the other Proscout skills. Run each step's skill instructions in order and keep all work in the `prospects/` folder so every step builds on the last.

```text
generate-icp → find-buying-signals → research-lead → build-persona → write-cold-email → write-followup
                                                                                ↘ later: analyze-lost-deal
```

## Steps

1. **ICP:** if `prospects/icp.md` is missing, run **generate-icp**. Confirm the ICP with the user before spending searches.
2. **Signals:** run **find-buying-signals**. Show the ranked table and ask which companies to pursue (default: the top 3 rated high or medium).
3. **Per company**, for each chosen company:
   - **research-lead** → `prospects/<domain>/research.json`
   - Skip the company if it's a clear bad fit or no decision maker was found, and say why.
   - **build-persona** → `prospects/<domain>/persona.json`
   - **write-cold-email** → `prospects/<domain>/emails.json` (must pass its checks)
4. **Follow-ups (optional):** if the user wants a sequence, run **write-followup** for steps 2..N, ending with the breakup email.
5. **Summary:** one table with company, signal, contact, fit, recommended variant, and any open warnings. Point to the files.

## Ground rules for the whole run
- Facts only from sources; inferences labeled. Never invent people, emails, numbers or events.
- Ask before running many paid API calls (Tavily, Apollo or Prospeo credits). Say roughly how many each step uses.
- Nothing is sent automatically. The user reviews and sends from their own inbox, or imports into the Proscout app, which handles approvals, unsubscribe links, suppression lists and daily send limits.
- Cold email laws differ by country (CAN-SPAM, GDPR, CASL). Remind the user once to include a real postal address and an opt-out, and to respect them.
