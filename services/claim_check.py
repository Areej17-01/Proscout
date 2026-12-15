"""Flag statistics in a draft that appear in neither the playbook nor the lead data.

A warning, never a block: issues go into the variant's quality_issues. It errs
toward flagging, so a real number phrased differently ("two times" vs "2x")
may still be flagged for a human to check.
"""

from __future__ import annotations

import json
import re
from typing import Any

_NUM = r"\d[\d,]*(?:\.\d+)?"
CLAIM_PATTERNS = [
    # percentages: 20%, 20 %, 20 percent, 20 per cent
    re.compile(rf"(?<![\w.]){_NUM}\s*(?:%|percent\b|per\s+cent\b)", re.IGNORECASE),
    # currency: $80M, $1,200, EUR/GBP symbols, with optional k/m/b or words
    re.compile(rf"[$€£]\s?{_NUM}(?:\s*(?:k|m|mm|bn|b)\b|\s*(?:thousand|million|billion)\b)?", re.IGNORECASE),
    # amounts in words: 3 million, 1.5 billion
    re.compile(rf"(?<![\w.$€£]){_NUM}\s*(?:million|billion)\b", re.IGNORECASE),
    # multiples: 3x, 3 x, 3×, 2 times
    re.compile(rf"(?<![\w.]){_NUM}\s*(?:x\b|×|times\b)", re.IGNORECASE),
]


def normalize(text: str) -> str:
    out = (text or "").lower()
    out = re.sub(r"per\s+cent", "%", out)
    out = out.replace("percent", "%")
    out = out.replace("billion", "b").replace("million", "m").replace("thousand", "k")
    out = out.replace("×", "x").replace("times", "x")
    return re.sub(r"[\s,]+", "", out)


def _in_corpus(needle: str, corpus: str) -> bool:
    """Substring match that does not count '20%' as found inside '120%' or '1.20%'."""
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
            value = match.group(0).strip()
            # skip a match already covered by a longer one ("$3 million" vs "3 million")
            if any(start <= match.start() < start + len(seen) for start, seen in found):
                continue
            found.append((match.start(), value))
    return [value for _, value in sorted(found)]


def claim_check(text: str, corpus: str) -> list[str]:
    normalized_corpus = normalize(corpus)
    issues: list[str] = []
    for claim in find_claims(text):
        if not _in_corpus(normalize(claim), normalized_corpus):
            issue = f"Unverified claim: '{claim}' is not in your playbook or lead data"
            if issue not in issues:
                issues.append(issue)
    return issues


def claim_corpus(*parts: Any) -> str:
    """Join playbook text, lead profile, persona and campaign text into one searchable string."""
    chunks = []
    for part in parts:
        if part is None:
            continue
        if isinstance(part, (dict, list)):
            chunks.append(json.dumps(part, ensure_ascii=False, default=str))
        else:
            chunks.append(str(part))
    return "\n".join(chunks)
