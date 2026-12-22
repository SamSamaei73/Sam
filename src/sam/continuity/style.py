"""Response style: concise by default, detail only when the owner asks.

Trusted runtime logic, not a model choice: the owner's ``response.style``
setting plus a per-turn check for an explicit request for detail ("explain",
"why?", "in detail", "full report", "teach me", Persian equivalents).
"""

from __future__ import annotations

import re

_DETAIL = re.compile(
    r"\b(?:explain|explanation|in\s+detail|detailed|details|why\b|full\s+report|teach\s+me|"
    r"elaborate|step[\s-]by[\s-]step|walk\s+me\s+through|tell\s+me\s+more|more\s+detail|"
    r"go\s+deeper|long\s+version|thorough(?:ly)?|comprehensive|write\s+(?:a|an|the)\s+"
    r"(?:report|essay|article|document|plan|guide|story|email|letter))"
    r"|توضیح\s*بده|توضیح\s*کامل|با\s*جزئیات|چرا|کامل\s*بگو|یادم\s*بده|مفصل",
    re.I,
)

CONCISE = (
    "RESPONSE STYLE (the owner's standing preference, enforced by Sam): be brief and direct. "
    'Answer in 1-4 short sentences, or a short confirmation for an action ("Done.", '
    '"Opened.", "Paused."). No preamble, no restating the question, no recap, no '
    "headings or bullet lists unless asked, and never explain how Sam works internally. "
    "If more could help, answer briefly and offer one short follow-up. Give a long or "
    "detailed answer ONLY when the owner asks (explain, why, details, full report, teach me)."
)
BALANCED = (
    "RESPONSE STYLE (owner setting): clear and reasonably short. Prefer a few sentences; "
    "use a short list only when it really helps. Expand only if the owner asks."
)
DETAILED_TURN = (
    "RESPONSE STYLE: the owner asked for detail in this message, so a complete, well "
    "structured answer is right this time. Stay focused; no filler."
)


def wants_detail(message: str) -> bool:
    return bool(_DETAIL.search(message))


def instruction(style: str | None, message: str) -> str:
    if wants_detail(message) or style == "detailed":
        return DETAILED_TURN
    if style == "balanced":
        return BALANCED
    return CONCISE


__all__ = ["BALANCED", "CONCISE", "DETAILED_TURN", "instruction", "wants_detail"]
