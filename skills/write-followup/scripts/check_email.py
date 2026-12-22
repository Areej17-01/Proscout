#!/usr/bin/env python3
"""Measurable checks for an outbound email draft. Language judgement is a separate review.

Standard library only. Mirrors Proscout's code checks and claim check.

Usage:
  python check_email.py --draft draft.json --facts prospects/acme.com/ [--kind cold|followup|breakup]

draft.json: {"subject": "...", "body": "...", "contact_name": "Jane Doe", "company_name": "Acme"}
            (or a list of such drafts)
--facts: files or folders whose text counts as known facts (research.json, persona.json,
         your offer/playbook notes). Every statistic in the draft must appear in them.

Exit code 0 when every draft passes, 1 otherwise. Prints each issue.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys

LIMITS = {"cold": (60, 120), "followup": (0, 90), "breakup": (0, 50)}
SUBJECT_MAX = {"cold": 80, "followup": 50, "breakup": 50}
FILLER = (
    "just following up", "just checking in", "bumping this", "did you see my last email",
    "per my last email", "touching base", "i hope this email finds you well", "i wanted to reach out",
)
PLACEHOLDER_RE = re.compile(r"\[[A-Za-z _]+\]|\{[A-Za-z_ ]+\}|<[A-Z_ ]+>")
_NUM = r"\d[\d,]*(?:\.\d+)?"
CLAIM_PATTERNS = [
    re.compile(rf"(?<![\w.]){_NUM}\s*(?:%|percent\b|per\s+cent\b)", re.IGNORECASE),
    re.compile(rf"[$€£]\s?{_NUM}(?:\s*(?:k|m|mm|bn|b)\b|\s*(?:thousand|million|billion)\b)?", re.IGNORECASE),
    re.compile(rf"(?<![\w.$€£]){_NUM}\s*(?:million|billion)\b", re.IGNORECASE),
    re.compile(rf"(?<![\w.]){_NUM}\s*(?:x\b|×|times\b)", re.IGNORECASE),
]


def normalize(text: str) -> str:
    out = (text or "").lower()
    out = re.sub(r"per\s+cent", "%", out).replace("percent", "%")
    out = out.replace("billion", "b").replace("million", "m").replace("thousand", "k")
    out = out.replace("×", "x").replace("times", "x")
    return re.sub(r"[\s,]+", "", out)


def in_corpus(needle: str, corpus: str) -> bool:
    start = corpus.find(needle)
    while start != -1:
        before = corpus[start - 1] if start > 0 else ""
        if not (before.isdigit() or before == "."):
            return True
        start = corpus.find(needle, start + 1)
    return False


def find_claims(text: str) -> list[str]:
    found: list[tuple[int, str]] = []
    for pattern in CLAIM_PATTERNS:
        for match in pattern.finditer(text or ""):
            if any(start <= match.start() < start + len(seen) for start, seen in found):
                continue
            found.append((match.start(), match.group(0).strip()))
    return [value for _, value in sorted(found)]


def load_facts(paths: list[str]) -> str:
    chunks = []
    for path in paths:
        files = [path]
        if os.path.isdir(path):
            files = [os.path.join(path, n) for n in sorted(os.listdir(path))
                     if n.endswith((".json", ".md", ".txt"))]
        for name in files:
            try:
                with open(name, encoding="utf-8") as handle:
                    chunks.append(handle.read())
            except OSError:
                print(f"warning: could not read {name}", file=sys.stderr)
    return "\n".join(chunks)


def check(draft: dict, kind: str, corpus: str) -> list[str]:
    issues: list[str] = []
    subject = str(draft.get("subject") or "").strip()
    body = str(draft.get("body") or "").replace("\\n", "\n").strip()
    words = body.split()
    low, high = LIMITS[kind]

    if not subject or not body:
        return ["Subject or body is empty"]
    if len(words) > high:
        issues.append(f"Body is {len(words)} words (max {high})")
    if len(words) < low:
        issues.append(f"Body is {len(words)} words (min {low})")
    if len(subject) > SUBJECT_MAX[kind]:
        issues.append(f"Subject is {len(subject)} characters (max {SUBJECT_MAX[kind]})")
    if subject.lower().startswith(("re:", "fwd:", "fw:")):
        issues.append('Subject must not start with "Re:" or "Fwd:"')
    if words and words[0] == "I":
        issues.append('Body must not start with "I"')
    if PLACEHOLDER_RE.search(subject + "\n" + body):
        issues.append("Contains a placeholder like [Name] or {company}")
    lowered = f"{subject}\n{body}".lower()
    for phrase in FILLER:
        if phrase in lowered:
            issues.append(f'Filler phrase: "{phrase}"')
    if re.search(r"\bunsubscribe\b", lowered):
        issues.append("Do not write an unsubscribe line; the sending tool adds it")
    names = [str(n).lower() for n in (draft.get("company_name"), draft.get("contact_name")) if n]
    first = str(draft.get("contact_name") or "").split()
    if first:
        names.append(first[0].lower())
    if names and not any(n in lowered for n in names):
        issues.append("Mentions neither the company name nor the contact's name")
    normalized_corpus = normalize(corpus)
    for claim in find_claims(f"{subject}\n{body}"):
        if not in_corpus(normalize(claim), normalized_corpus):
            issues.append(f"Unverified claim: '{claim}' is not in the facts")
    return list(dict.fromkeys(issues))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--draft", required=True)
    parser.add_argument("--facts", nargs="*", default=[])
    parser.add_argument("--kind", choices=sorted(LIMITS), default="cold")
    args = parser.parse_args()

    with open(args.draft, encoding="utf-8") as handle:
        data = json.load(handle)
    drafts = data.get("variants") if isinstance(data, dict) and "variants" in data else data
    drafts = drafts if isinstance(drafts, list) else [drafts]
    corpus = load_facts(args.facts)

    failed = False
    for index, draft in enumerate(drafts, start=1):
        issues = check(draft, args.kind, corpus)
        label = draft.get("angle") or f"draft {index}"
        if issues:
            failed = True
            print(f"FAIL {label}")
            for issue in issues:
                print(f"  - {issue}")
        else:
            print(f"PASS {label}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
