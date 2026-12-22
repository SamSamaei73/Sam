"""When does a request need the live web? (Deterministic; no model.)

Explicit research ("research X", "look up X", "search the web for X") and
time-sensitive questions ("latest", "today", "news", prices, versions,
"what's happening in …") need current sources. Personal questions ("my
latest…", "what do you remember…") and app commands never do.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_EXPLICIT = re.compile(
    r"^(?:(?:hey\s+)?sam[,!]?\s+)?(?:please\s+|can\s+you\s+|could\s+you\s+)?"
    r"(?:research|look\s+up|google|"
    r"search\s+(?:the\s+)?(?:web|internet|online)\s+(?:for|about)?|"
    r"(?:find|check)\s+(?:out\s+)?online|browse\s+(?:the\s+web\s+)?for|"
    r"do\s+(?:some\s+)?research\s+(?:on|about|into))\s+(?P<q>.+)$",
    re.I | re.S,
)
_EXPLICIT_FA = re.compile(
    r"(?:درباره|در\s*مورد)?\s*(?P<q>.+?)\s+(?:رو|را)?\s*(?:تحقیق|جستجو|سرچ)\s*کن"
    r"|(?:تحقیق|جستجو|سرچ)\s*کن\s*(?:درباره|در\s*مورد)?\s*(?P<q2>.+)"
)
_CURRENT = re.compile(
    r"\b(?:latest|newest|most\s+recent|recent(?:ly)?|today|tonight|yesterday|"
    r"this\s+(?:week|month|year)|right\s+now|currently|current|at\s+the\s+moment|"
    r"news|headlines?|breaking|happening|going\s+on|update[sd]?\s+on|"
    r"price\s+of|prices?|stock|exchange\s+rate|weather|forecast|score[sd]?|"
    r"released?|release\s+date|version\s+of|new\s+version|election|"
    r"20(?:2[5-9]|3\d))\b",
    re.I,
)
_CURRENT_FA = re.compile(
    r"(?:آخرین|جدیدترین|اخبار|خبر|امروز|الان|این\s*هفته|قیمت|نرخ|اوضاع|چه\s*خبر)"
)
_QUESTION = re.compile(
    r"[?؟]\s*$|^(?:what|what's|whats|who|whom|which|when|where|why|how|is|are|was|were|"
    r"does|do|did|can|will|should|tell\s+me|and|what\s+about|compare)\b|"
    r"^(?:چه|چرا|چطور|کی|کجا|آیا|چند|کدوم|کدام)",
    re.I,
)
# Never web: the owner's own data, Sam itself, app control, memory commands.
_PERSONAL = re.compile(
    r"\b(?:my|me|mine|i|i'm|i've|we|we're|we've|us|our|ours|remember|forget|"
    r"you\s+remember|about\s+me|"
    r"this\s+chat|this\s+conversation|our\s+conversation|we\s+(?:discussed|talked)|"
    r"earlier|handbook|document|pdf|file|folder|knowledge)\b"
    r"|(?:من|یادت|حافظه)",
    re.I,
)
_COMMAND = re.compile(
    r"^(?:open|launch|start|close|quit|play|pause|resume|stop|skip|next|previous|"
    r"click|double[-\s]?click|right[-\s]?click|type|press|scroll|move|center|zoom|"
    r"create\s+an?\s+image|draw|remember|forget)\b",
    re.I,
)
MAX_QUERY = 300


@dataclass(frozen=True)
class WebNeed:
    query: str
    recency: bool  # prefer recent results
    explicit: bool


def web_need(text: str) -> WebNeed | None:
    message = " ".join(text.split())
    if not message or len(message) > 1000 or _COMMAND.search(message):
        return None
    explicit = _EXPLICIT.match(message)
    if explicit:
        query = explicit.group("q").strip(" ?.!")
        return (
            WebNeed(query[:MAX_QUERY], bool(_CURRENT.search(query)), True)
            if query
            else None
        )
    fa = _EXPLICIT_FA.search(message)
    if fa:
        query = (fa.group("q") or fa.group("q2") or "").strip(" ؟?.!")
        if query:
            return WebNeed(query[:MAX_QUERY], bool(_CURRENT_FA.search(query)), True)
    if _PERSONAL.search(message):
        return None
    if (_CURRENT.search(message) or _CURRENT_FA.search(message)) and _QUESTION.search(
        message
    ):
        return WebNeed(message.strip(" ?؟")[:MAX_QUERY], True, False)
    return None


def follow_up(text: str) -> bool:
    """A short question that continues the previous research topic."""

    message = " ".join(text.split())
    return (
        0 < len(message.split()) <= 25
        and bool(_QUESTION.search(message))
        and not _COMMAND.search(message)
        and not re.search(
            r"\b(?:remember|forget|about\s+me|my)\b|حافظه|یادت", message, re.I
        )
    )


__all__ = ["WebNeed", "follow_up", "web_need"]
