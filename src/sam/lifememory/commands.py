"""The owner's natural-language Memory commands, handled by trusted code
before any model: "remember that…", "what do you remember about me?",
"why do you think I prefer…?", "forget that…", temporary conversation.

Deterministic, bilingual (English/Persian), provider-independent. Answers
come from the Memory system itself, with provenance, never from a model's
guess about what it might remember.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass

from sam.lifememory import extract as ex
from sam.lifememory.engine import LifeMemoryEngine
from sam.lifememory.models import KIND_LABEL, Domain, LifeMemory, Temporal

_I = re.IGNORECASE
_ABOUT_ME = re.compile(
    r"\bwhat\s+(?:do|did)\s+you\s+(?:remember|know|recall)\s+about\s+me\b|"
    r"\bwhat\s+have\s+you\s+learn(?:ed|t)\s+about\s+me\b|\btell\s+me\s+what\s+you\s+know\s+about\s+me\b|"
    r"(?:درباره|راجع\s*به)\s*(?:من|خودم)\s*چی\s*(?:می\s*دونی|یادته|میدونی)",
    _I,
)
_ABOUT_PROJECT = re.compile(
    r"\bwhat\s+(?:do|did)\s+you\s+(?:know|remember)\s+about\s+(?:my|our|the)\s+(?P<name>[\w-]{2,40})\s+"
    r"(?:project|app|codebase)\b",
    _I,
)
_WHY = re.compile(
    r"\bwhy\s+do\s+you\s+think\s+i\s+(?P<what>(?:prefer|like|want|dislike|hate)\b.+?)\??$|"
    r"\bwhy\s+do\s+you\s+(?:know|think)\s+(?:that\s+)?(?P<what2>.+?)\??$",
    _I,
)
_FORGET = re.compile(
    r"^\s*(?:sam[,،]?\s*)?(?:please\s+)?forget\s+(?:that\s+|about\s+)?(?P<what>.{3,300}?)[.!]?\s*$|"
    r"^\s*(?P<what2>.{3,200}?)\s*رو\s*فراموش\s*کن\s*$",
    _I,
)
_TEMP_ON = re.compile(
    r"\b(?:don'?t|do\s+not)\s+remember\s+(?:this|anything\s+from\s+this)(?:\s+conversation)?\b|"
    r"\boff\s+the\s+record\b|\b(?:start|turn\s+on)\s+(?:a\s+)?temporary\s+conversation\b|"
    r"این\s*گفتگو\s*رو\s*(?:یادت\s*نگه\s*ندار|به\s*خاطر\s*نسپار)",
    _I,
)
_TEMP_OFF = re.compile(
    r"\b(?:end|stop|turn\s+off)\s+(?:the\s+)?temporary\s+conversation\b|\byou\s+can\s+remember\s+again\b|"
    r"دوباره\s*می\s*تونی\s*یادت\s*بمونه",
    _I,
)
_RECALL = re.compile(
    r"\bwhat\s+(?:did|have)\s+i\s+(?:tell|told|say|said|mention(?:ed)?)\b|\bwhat\s+was\s+that\s+thing\b|"
    r"\bi\s+told\s+you\b|\bwho\s+(?:was|is)\s+(?:helping|working)\b|\bdo\s+you\s+remember\b|"
    r"\bremind\s+me\s+what\b|بهت\s*گفته\s*بودم|یادته",
    _I,
)

EN = {
    "stored": "Got it. I'll remember that.",
    "stored_pref": "Got it. I'll remember that and follow it from now on, where my safety rules allow.",
    "updated": "I already had that; I've refreshed it.",
    "secret": "I won't keep passwords, keys or codes in Memory. Keep those in your Keychain.",
    "temporary": "This is a temporary conversation, so I'm not saving new memories right now.",
    "nothing": "I don't have anything saved about you yet. Tell me what you'd like me to keep, or say “remember that…”.",
    "intro": "Here's what I remember about you:",
    "manage": "You can see, correct or delete all of it in Memory & Personalization.",
    "temp_on": "Okay, temporary conversation. I won't save new memories until you turn it off.",
    "temp_off": "Okay, I'll learn from our conversations again.",
    "forgot": "Done, I've forgotten: {what}",
    "forget_none": "I couldn't find that in my memory.",
    "forget_which": "I found more than one thing that could match. Which one should I forget?",
    "why_none": "I don't have a saved preference like that.",
    "project_none": "I don't have anything saved about that project yet.",
    "project_intro": "Here's what I know about {name}:",
    "recall_intro": "Here's what I have from what you told me:",
    "recall_none": "I don't have anything saved about that.",
    "rejected": "I didn't save that.",
}
FA = {
    "stored": "باشه، یادم می‌مونه.",
    "stored_pref": "باشه، یادم می‌مونه و از این به بعد، تا جایی که قوانین امنیتی‌ام اجازه بده، رعایتش می‌کنم.",
    "updated": "این رو از قبل داشتم؛ به‌روزش کردم.",
    "secret": "رمز، کلید یا کد رو توی حافظه نگه نمی‌دارم. این‌ها رو توی Keychain نگه دار.",
    "temporary": "این یه گفتگوی موقته، الان خاطره‌ی جدیدی ذخیره نمی‌کنم.",
    "nothing": "هنوز چیزی درباره‌ات ذخیره نکردم. هر چی می‌خوای بگو، یا بگو «یادت باشه…».",
    "intro": "این‌ها رو درباره‌ات یادمه:",
    "manage": "همه‌اش رو می‌تونی توی «حافظه و شخصی‌سازی» ببینی، اصلاح یا پاک کنی.",
    "temp_on": "باشه، گفتگوی موقت. تا خاموشش نکنی چیز جدیدی ذخیره نمی‌کنم.",
    "temp_off": "باشه، دوباره از گفتگوهامون یاد می‌گیرم.",
    "forgot": "انجام شد، فراموشش کردم: {what}",
    "forget_none": "اون رو توی حافظه‌ام پیدا نکردم.",
    "forget_which": "بیشتر از یه مورد پیدا کردم. کدوم رو فراموش کنم؟",
    "why_none": "چنین ترجیحی ذخیره نکردم.",
    "project_none": "هنوز چیزی درباره‌ی این پروژه ذخیره نکردم.",
    "project_intro": "این‌ها رو درباره‌ی {name} می‌دونم:",
    "recall_intro": "از چیزهایی که بهم گفتی این‌ها رو دارم:",
    "recall_none": "چیزی درباره‌اش ذخیره نکردم.",
    "rejected": "این رو ذخیره نکردم.",
}
_SECTIONS = {
    "en": {
        "preferences": "Preferences",
        "projects": "Projects",
        "goals": "Goals",
        "work": "Work and routines",
        "personal": "Personal context",
        "recent": "Recently",
    },
    "fa": {
        "preferences": "ترجیح‌ها",
        "projects": "پروژه‌ها",
        "goals": "هدف‌ها",
        "work": "کار و روال‌ها",
        "personal": "زمینه‌ی شخصی",
        "recent": "اخیراً",
    },
}


@dataclass(frozen=True)
class CommandReply:
    reply: str
    kind: str  # remember / recall / forget / temporary / summary / why
    memory_ids: tuple[str, ...] = ()


def _bullet(memory: LifeMemory) -> str:
    when = memory.created_at.date().isoformat()
    note = " (temporary)" if memory.temporal is Temporal.TEMPORARY else ""
    return f"• {memory.content}{note} ({KIND_LABEL[memory.kind].lower()}, {when})"


class MemoryCommands:
    def __init__(
        self,
        engine: LifeMemoryEngine,
        *,
        temporary: Callable[[], bool],
        set_temporary: Callable[[bool], None],
    ) -> None:
        self._engine = engine
        self._temporary = temporary
        self._set_temporary = set_temporary

    def handle(
        self, message: str, language: str, *, conversation_ref: str | None = None
    ) -> CommandReply | None:
        t = FA if language == "fa" else EN
        original = message.strip()
        # Persian joins word parts with ZWNJ or spaces: match on a normalised
        # copy; anything stored keeps the owner's original text.
        text = original.replace("\u200c", " ")
        if _TEMP_ON.search(text):
            self._set_temporary(True)
            return CommandReply(t["temp_on"], "temporary")
        if _TEMP_OFF.search(text):
            self._set_temporary(False)
            return CommandReply(t["temp_off"], "temporary")
        if _ABOUT_ME.search(text):
            return self._summary(language)
        project = _ABOUT_PROJECT.search(text)
        if project:
            return self._project(project.group("name"), language)
        if ex.explicit_body(text) is not None and not ex.is_question(text):
            if self._temporary():
                return CommandReply(t["temporary"], "remember")
            report = self._engine.observe(original, conversation_ref=conversation_ref)
            if "secret_like_content" in report.rejected:
                return CommandReply(t["secret"], "remember")
            ids = report.stored + report.updated
            if not ids:
                return CommandReply(t["rejected"], "remember")
            stored = self._engine.store.get(ids[0])
            if report.updated and not report.stored:
                return CommandReply(t["updated"], "remember", ids)
            key = (
                "stored_pref"
                if stored and stored.domain is Domain.PREFERENCE
                else "stored"
            )
            return CommandReply(t[key], "remember", ids)
        forget = _FORGET.match(text)
        if forget:
            what = forget.group("what") or forget.group("what2")
            found = self._engine.forget_matching(what)
            if not found:
                return CommandReply(t["forget_none"], "forget")
            if len(found) > 1:
                return CommandReply(
                    t["forget_which"] + "\n" + "\n".join(_bullet(m) for m in found),
                    "forget",
                )
            return CommandReply(
                t["forgot"].format(what=found[0].content),
                "forget",
                (found[0].memory_id,),
            )
        why = _WHY.search(text)
        if why:
            return self._why(why.group("what") or why.group("what2"), language)
        return None

    def recall_from_memory(self, message: str, language: str) -> CommandReply | None:
        """Used only when no language model can answer: list what Memory has."""

        if not _RECALL.search(message.replace("\u200c", " ")):
            return None
        t = FA if language == "fa" else EN
        hits = [
            s.memory
            for s in self._engine.retrieve(message, limit=4)
            if s.score >= 0.25 and not s.memory.anchor
        ][:3]
        if not hits:
            return CommandReply(t["recall_none"], "recall")
        return CommandReply(
            t["recall_intro"] + "\n" + "\n".join(_bullet(m) for m in hits),
            "recall",
            tuple(m.memory_id for m in hits),
        )

    @staticmethod
    def is_recall(message: str) -> bool:
        return bool(_RECALL.search(message.replace("\u200c", " ")))

    def _summary(self, language: str) -> CommandReply:
        t = FA if language == "fa" else EN
        sections = self._engine.summary()
        names = _SECTIONS["fa" if language == "fa" else "en"]
        lines: list[str] = []
        ids: list[str] = []
        shown: set[str] = set()
        for key in ("preferences", "projects", "goals", "work", "personal", "recent"):
            items = [m for m in sections[key] if m.memory_id not in shown][:3]
            if not items:
                continue
            lines.append(f"{names[key]}:")
            for memory in items:
                shown.add(memory.memory_id)
                ids.append(memory.memory_id)
                lines.append(_bullet(memory))
        if not lines:
            return CommandReply(t["nothing"], "summary")
        return CommandReply(
            "\n".join([t["intro"], *lines, t["manage"]]), "summary", tuple(ids)
        )

    def _project(self, name: str, language: str) -> CommandReply:
        t = FA if language == "fa" else EN
        project = (
            "sam"
            if name.lower() == "sam"
            else ex.project_of(f"Project {name.title()}") or name.lower()
        )
        hits = [
            s.memory
            for s in self._engine.retrieve(f"{name} project", project=project, limit=8)
            if s.memory.scope == f"project:{project}"
            and s.memory.subject != f"project:{project}"
        ]
        if not hits:
            return CommandReply(t["project_none"], "recall")
        return CommandReply(
            t["project_intro"].format(name=name)
            + "\n"
            + "\n".join(_bullet(m) for m in hits),
            "recall",
            tuple(m.memory_id for m in hits),
        )

    def _why(self, what: str, language: str) -> CommandReply | None:
        """'Why do you think …?': the memory behind it, with provenance.
        Nothing relevant -> None, so the model answers with normal context."""

        t = FA if language == "fa" else EN
        hits = [
            s
            for s in self._engine.retrieve(what, limit=4)
            if s.relevance >= 0.2 and not s.memory.anchor
        ]
        if not hits:
            return None
        memory = hits[0].memory
        why = self._engine.why(memory.memory_id) or {}
        evidence = why.get("evidence") or []
        first = memory.created_at.date().isoformat()
        latest = next((e.excerpt for e in evidence if e.excerpt), None)  # type: ignore[attr-defined]
        if language == "fa":
            reply = (
                f"«{memory.content}» — {KIND_LABEL[memory.kind]}. "
                f"{memory.evidence_count} بار دیده شده، اولین بار {first}."
            )
        else:
            times = (
                "once"
                if memory.evidence_count == 1
                else f"{memory.evidence_count} times"
            )
            reply = (
                f"Because of this memory: “{memory.content}” ({KIND_LABEL[memory.kind].lower()}). "
                f"It came up {times}, first on {first}"
            )
            reply += f"; most recently you said: “{latest}”." if latest else "."
        return CommandReply(reply + "\n" + t["manage"], "why", (memory.memory_id,))


__all__ = ["CommandReply", "MemoryCommands"]
