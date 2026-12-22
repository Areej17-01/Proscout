---
name: write-followup
description: Write a follow-up or final "breakup" email after a B2B cold email got no reply - each one adds a new angle or new value instead of nagging, and passes a strict quality review. Use when the user wants a follow-up email, a sequence of follow-ups, a bump, or a last-touch breakup email for a prospect who did not reply. Part of the Proscout outbound skills.
---

# Write a follow-up

A good follow-up gives the prospect a new reason to reply. It never nags.

## Inputs
- The **first email** that was sent (subject and body), and any previous follow-ups with their angles.
- Which step this is, out of how many (for example 2 of 3). **The last step is the breakup email.**
- Days since the first email.
- Prospect facts: `prospects/<domain>/research.json` and `persona.json` if they exist.
- What the user sells (`prospects/icp.md`), and the sender name.

## Pick the angle
Use ONE angle the earlier emails did not use, grounded in the persona's `motivation_triggers`, a recent signal, or a pain point from the research.

## Rules
- Add ONE new piece of value or a new angle. Never repeat the first email's pitch.
- Never claim or imply they opened, read, saw or ignored anything.
- Reference something real from the research or persona.
- Body: max **90 words** for a follow-up, max **50 words** for the breakup email (including greeting and sign-off).
- One easy CTA: a yes/no question or a short call.
- Don't start the body with "I".
- Subject: fresh and honest, max 50 characters, never starting with "Re:" or "Fwd:".
- Respect the persona's tone and email don'ts.
- No filler: "just following up", "just checking in", "bumping this", "did you see my last email", "per my last email", "touching base", "I hope this email finds you well", "I wanted to reach out", or any paraphrase.
- If what we sell is unknown, make no claims about our product, features, integrations or results.
- **Breakup email:** short, polite close-the-loop; clearly say it's the last email; no guilt or pressure; make "not now" easy to say.
- Plain text. No unsubscribe line or address. No placeholders.

Save to `prospects/<domain>/followup-<step>.json`:
```json
{"subject": "...", "body": "...", "angle_used": "short label", "why_this_works": "one sentence",
 "contact_name": "...", "company_name": "..."}
```

## Quality gate (never skip)

1. Measurable checks:
   ```bash
   python <this-skill>/scripts/check_email.py --draft prospects/<domain>/followup-<step>.json --facts prospects/<domain>/ prospects/icp.md --kind followup
   ```
   Use `--kind breakup` for the final email.
2. Strict editor review. FAIL the draft for any of these (judge the meaning, not exact wording):
   1. Generic filler or nagging, or a paraphrase of it
   2. Claims or implies they opened, read, saw or ignored a previous email
   3. Repeats the first email's pitch instead of adding something new
   4. States a fact, number, customer or event about them or us that isn't in the facts
   5. Has no reference to anything real from the facts
   6. More than one CTA, or the CTA isn't easy
   7. Breaks a persona email "don't"
   8. (Breakup only) Guilt, pressure or passive aggression, or doesn't clearly say it's the last email
3. Rewrite to fix ALL issues (at most 2 attempts). Show any issue that remains to the user.

## Sequence tip
If the user wants a whole sequence, write each step with a different angle and space them out (for example day 3, day 7, day 14). The last one is the breakup email.
