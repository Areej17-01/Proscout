---
name: generate-icp
description: Write a precise B2B Ideal Customer Profile (ICP) for outbound sales. Use when the user wants to define who to sell to, build an ICP, find target customers or segments for a product, or turn a few best-customer domains into a target profile. Part of the Proscout outbound skills.
---

# Generate an Ideal Customer Profile

An ICP is the target definition every later step uses: finding buying signals, scoring fit, and writing outreach. Make it specific enough that a stranger could say "fit" or "not a fit" for any company.

## Pick the mode from what the user gives you

| User gives | Mode |
|---|---|
| A product or offer description (30+ characters) | **A. Suggest 3 ICPs** |
| Industry, size, region, target title, problem solved | **B. One ICP from parameters** |
| 2–20 domains of their best customers | **C. ICP from sample customers** |

If none of these is clear, ask one short question: "What do you sell, and who are your best customers today?"

### A. Suggest 3 ICPs from a product description
Suggest 3 meaningfully different ICPs (different industries, sizes, or use cases), ordered from most to least likely to convert. For each: `title`, `icp_description` (2–3 paragraphs), `best_for` (one sentence on why this segment is a strong fit), `estimated_market_size` (small/medium/large). Let the user pick one.

### B. One ICP from parameters
Write `icp_title` and `icp_description` (2–3 paragraphs) covering: company characteristics, decision-maker profile, likely pain points, buying triggers, and **what good fit looks like vs bad fit**.

### C. ICP from sample customers
Research the domains (use web search or fetch their sites; do not rely on memory alone). Find what they share: industry/vertical, company size range, geographic focus, likely buyer title, common pain points, growth stage. Return `icp_title`, `icp_description` (2–3 paragraphs), `key_patterns` (3+ bullet patterns), `suggested_campaign_name`.

## Every ICP must include

- **Company profile:** industry, size (employees), region, growth or funding stage
- **Decision maker:** 1–3 target job titles, plus who influences the deal
- **Pain points:** what hurts for them right now, in their words
- **Buying triggers:** events that make them likely to buy now (raised funding, hiring a specific role, new market, new leader, tech change)
- **Good fit vs bad fit:** concrete disqualifiers (too small, wrong model, already locked into a competitor)

## Save it

Write the chosen ICP to `prospects/icp.md` (create the folder if needed) with this header so other Proscout skills can reuse it:

```markdown
# ICP: <title>
Offer: <one line on what the user sells>
Target titles: <title 1>, <title 2>

<icp_description>

## Buying triggers
- ...
## Bad fit
- ...
```

Then suggest the next step: **find-buying-signals** to find companies matching this ICP that are showing intent right now.
