"""Deterministic conversation checkpoints.

A compact record of a thread: what was discussed, the important things the
owner said (problems, decisions, goals, plans), open items and what Sam said
it would do. Built from the stored turns by trusted code with no model call,
so it works offline, costs nothing and cannot be steered by a reply.
Feelings appear only when Personal Reflection Memory is on; secret-looking
text never does.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from sam.continuity.store import NOT_SAVED, Turn
from sam.lifememory import extract as ex
from sam.lifememory.models import norm
from sam.lifememory.policy import secret_like

MAX_LINE = 220
MAX_SAID = 6
MAX_OPEN = 4

_SENTENCE = re.compile(r"(?<=[.!?؟])\s+|\n+")
_SALIENT = re.compile(
    r"\b(?:problem|issue|bug|broken|fix(?:ing|ed)?|working\s+on|currently|decid\w*|decision|"
    r"plan(?:ning)?|goal|need(?:s|ed)?\s+to|want(?:s|ed)?\s+to|should|must|remember|important|"
    r"priority|main|biggest|next|todo|to-do|deadline|tomorrow|later|still|blocked|waiting|"
    r"prefer|always|never|project|meeting|presentation|interview|started|finished|moving)\b"
    r"|مشکل|باگ|درست|تصمیم|برنامه|هدف|باید|می\s*خوام|می‌خوام|یادت\s*باشه|مهم|بعدی|فردا|هنوز|پروژه",
    re.I,
)
_OPEN = re.compile(
    r"\b(?:still|need(?:s)?\s+to|todo|to-do|next|later|tomorrow|not\s+yet|pending|unresolved|"
    r"waiting|follow[\s-]?up|haven't|hasn't|remaining|can't|cannot|doesn't\s+work|isn't\s+working)\b"
    r"|هنوز|باید|بعدا|فردا|کار\s*نمی\s*کنه",
    re.I,
)
_PROMISE = re.compile(
    r"\b(?:I'll|I\s+will|I'm\s+going\s+to|I\s+can\s+(?:also\s+)?(?:help|do|set|add|check))\b",
    re.I,
)
_NOISE = re.compile(
    r"^(?:ok(?:ay)?|thanks?(?:\s+you)?|thank\s+you|yes|no|sure|great|cool|nice|hi|hello|hey|"
    r"good\s+(?:morning|night|evening)|bye|مرسی|ممنون|باشه|سلام|خداحافظ)\b[\s.!]*$",
    re.I,
)


@dataclass(frozen=True)
class CheckpointText:
    summary: str
    open_items: str


def _short(text: str, limit: int = MAX_LINE) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENTENCE.split(text) if s and s.strip()]


def _feeling(text: str) -> bool:
    return bool(
        ex._FEELING.search(text) or ex._FEELING_FA.search(text)
    ) or ex.health_label(text)


def _usable(sentence: str, reflection: bool) -> bool:
    if len(sentence.split()) < 3 or _NOISE.match(sentence):
        return False
    if secret_like(sentence) or sentence in NOT_SAVED.values():
        return False
    return reflection or not _feeling(sentence)


def build(turns: Sequence[Turn], *, reflection_enabled: bool) -> CheckpointText | None:
    owner = [
        t for t in turns if t.role == "owner" and t.content not in NOT_SAVED.values()
    ]
    if not owner:
        return None
    said: list[str] = []
    open_items: list[str] = []
    seen: set[str] = set()
    questions: list[str] = []
    for turn in owner:
        for sentence in _sentences(turn.content):
            key = norm(sentence)
            if key in seen or not _usable(sentence, reflection_enabled):
                continue
            seen.add(key)
            if ex.is_question(sentence):
                questions.append(sentence)
                continue
            if _SALIENT.search(sentence):
                said.append(_short(sentence))
                if _OPEN.search(sentence):
                    open_items.append(_short(sentence, 160))
    if not said:
        # Nothing flagged as important: keep the owner's opening statement.
        first = next(
            (
                s
                for t in owner
                for s in _sentences(t.content)
                if _usable(s, reflection_enabled) and not ex.is_question(s)
            ),
            None,
        )
        if first:
            said.append(_short(first))
    sam = [t for t in turns if t.role == "sam"]
    for turn in sam[-3:]:
        for sentence in _sentences(turn.content)[:6]:
            if _PROMISE.search(sentence) and not secret_like(sentence):
                open_items.append("Sam said: " + _short(sentence, 160))
                break
    lines: list[str] = []
    topic = next(
        (
            s
            for t in owner
            for s in _sentences(t.content)
            if _usable(s, reflection_enabled)
        ),
        None,
    )
    if topic:
        lines.append("Started with: " + _short(topic, 160))
    if said:
        # The most recent important statements matter most.
        started = _short(topic, 160) if topic else None
        lines.extend("Owner said: " + s for s in said[-MAX_SAID:] if s != started)
    if questions:
        lines.append("Last question: " + _short(questions[-1], 160))
    if sam:
        last = next(
            (s for s in _sentences(sam[-1].content) if not secret_like(s)), None
        )
        if last:
            lines.append("Sam's last answer began: " + _short(last, 160))
    summary = "\n".join(dict.fromkeys(lines))
    if not summary:
        return None
    return CheckpointText(
        summary=summary[:2000],
        open_items="\n".join(dict.fromkeys(open_items[-MAX_OPEN:]))[:1000],
    )


__all__ = ["CheckpointText", "build"]
