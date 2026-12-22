---
name: write-cold-email
description: Write short, specific, evidence-backed B2B cold emails - 3 variants with different angles and subject lines - using only verified facts about the prospect, then check them for invented claims and filler. Use when the user wants a cold email, outreach email, first-touch message or sales email to a prospect. Part of the Proscout outbound skills.
---

# Write a cold email

Write emails that sound like a strong sales rep who did their homework. **Never invent metrics, customers or events.**

## Inputs
- **Prospect facts:** `prospects/<domain>/research.json` and `persona.json` (run **research-lead** and **build-persona** first if missing; if the user refuses, work from what they give you and say the email is less personalized).
- **The offer:** what the user sells. Read `prospects/icp.md` or ask. If the offer is unknown, do NOT describe a product, features, integrations or results; focus on their situation and ask a question.
- **Sender name** for the sign-off (otherwise sign off with just "Best,").
- Optional proof points (case studies, numbers): only use what the user gives you.

## Write 3 variants

Each variant uses a **different angle** (for example: a recent signal, a role-specific pain point, a question-led opener).

Rules:
- 60–120 words, plain text, greet by first name.
- One clear, low-friction ask (a yes/no question or a short call).
- Use the persona's tone, format, do's and don'ts, and subject-line style.
- Reference something real and recent from the research (with no made-up details).
- No placeholders like `[Name]` or `{company}`. No unsubscribe line or postal address (the sending tool adds those).
- Don't start the body with "I". No filler ("I hope this finds you well", "I wanted to reach out").

Save to `prospects/<domain>/emails.json`:
```json
{"variants": [
  {"angle": "short label", "subject": "...", "body": "...", "contact_name": "...", "company_name": "..."}
]}
```

## Check them (never skip)

1. **Measurable checks:**
   ```bash
   python <this-skill>/scripts/check_email.py --draft prospects/<domain>/emails.json --facts prospects/<domain>/ prospects/icp.md --kind cold
   ```
   This flags word count, subject length, placeholders, filler, a body starting with "I", missing names, and any **statistic (%, $, 3x, million) that isn't in the facts**.
2. **Editor review:** reread each variant as a strict editor. Fail it if it states any fact about them or us that isn't in the facts, has no real reference, has more than one ask, or breaks a persona "don't".
3. Fix every issue and recheck (at most 2 rewrites). If an issue remains, show it to the user instead of hiding it.

## Present
Show the 3 variants with their angles, recommend one and say why, and list any remaining warnings. Remind the user to send from their own inbox or the Proscout app (which adds unsubscribe links, suppression lists and daily limits). Offer **write-followup** for the next touch.
