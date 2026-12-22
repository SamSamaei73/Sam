"""Chat ↔ ResearchEngine: decide, research, hand evidence to the model.

Trusted code decides when the live web is needed (``sam.research.intent``);
the model then answers from a dated, numbered, untrusted evidence block and
cites ``[W1]``… The owner sees the sources (title, site, link). If research
can't run, Sam says so briefly instead of answering current questions from
stale training data.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel

from sam.research.engine import ResearchResult, context_block
from sam.research.intent import WebNeed, follow_up, web_need

_TAG = re.compile(r"\[W(\d{1,2})\]")


class WebSourceInfo(BaseModel):
    n: int
    title: str
    url: str
    site: str
    published: str | None = None


@dataclass(frozen=True)
class Research:
    context: str | None = None
    sources: tuple[WebSourceInfo, ...] = ()
    reply: str | None = None  # short-circuit answer (research unavailable)
    result: ResearchResult | None = None
    meta: dict[str, Any] = field(default_factory=dict)


_UNAVAILABLE = {
    "offline_only": ("Web research is off in Offline Only mode.",
                     "در حالت فقط آفلاین، جستجوی وب خاموش است."),
    "owner_disabled": ("Web research is blocked. Allow it in Permissions.",
                       "جستجوی وب مسدود است. در بخش دسترسی‌ها اجازه بده."),
    "not_allowed": ("Web research is blocked. Allow it in Permissions.",
                    "جستجوی وب مسدود است. در بخش دسترسی‌ها اجازه بده."),
    "failed": ("I couldn't reach the web just now, so I can't check current information.",
               "الان به اینترنت دسترسی نداشتم، پس نمی‌تونم اطلاعات به‌روز رو بررسی کنم."),
}  # fmt: skip


def _need(runtime: Any, message: str, thread_id: str | None) -> WebNeed | None:
    need = web_need(message)
    if need is not None:
        return need
    engine = getattr(runtime, "research", None)
    topic = engine.topic(thread_id) if engine is not None else None
    if topic and follow_up(message):
        return WebNeed(f"{topic} {message.strip(' ?؟')}"[:300], True, False)
    return None


def research_for(
    runtime: Any, message: str, thread_id: str | None, language: str
) -> Research | None:
    """None: this message doesn't need the web (or research isn't built in)."""

    from sam.cdi.router import parse_intent
    from sam.desktop.runtime import research_unavailable

    engine = getattr(runtime, "research", None)
    if engine is None or parse_intent(message) is not None:
        return None
    need = _need(runtime, message, thread_id)
    if need is None:
        return None
    fa = language == "fa"
    reason = research_unavailable(runtime)
    if reason is not None:
        runtime.activity.add("research", "Web research", "unavailable")
        return Research(reply=_UNAVAILABLE[reason][fa])
    result = engine.research(need.query, recency=need.recency)
    if not result.ok:
        runtime.activity.add("research", "Web research", result.reason or "failed")
        key = "not_allowed" if result.reason == "not_allowed" else "failed"
        return Research(reply=_UNAVAILABLE[key][fa], result=result)
    engine.remember_topic(thread_id, need.query)
    runtime.activity.add(
        "research",
        f"Web research: {len(result.sources)} sources",
        "completed",
    )
    sources = tuple(
        WebSourceInfo(
            n=s.n, title=s.title, url=s.url, site=s.site, published=s.published
        )
        for s in result.sources
    )
    return Research(context=context_block(result), sources=sources, result=result)


def used_sources(reply: str, sources: tuple[WebSourceInfo, ...]) -> list[WebSourceInfo]:
    cited = {int(n) for n in _TAG.findall(reply or "")}
    picked = [s for s in sources if s.n in cited]
    return picked or list(sources)


def strip_source_tags(reply: str) -> str:
    """Keep the [W1] markers readable as plain [1] footnotes."""

    return _TAG.sub(lambda m: f"[{m.group(1)}]", reply)


__all__ = [
    "Research",
    "WebSourceInfo",
    "research_for",
    "strip_source_tags",
    "used_sources",
]
