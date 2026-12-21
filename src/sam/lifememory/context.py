"""PersonalizationContextBuilder: a SMALL, trusted owner-context block.

query -> domain/scope -> retrieve -> rank -> compact -> selected model.

Provider-independent: the same block goes to Claude, a local Qwen/Llama, or
nothing at all (deterministic paths). Only memories relevant to this turn are
included, plus the owner's confirmed standing preferences; the full personal
store is never sent anywhere. Retrieved web/document text is never an input
here, so it cannot rewrite owner preferences.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from sam.lifememory import extract as ex
from sam.lifememory.engine import LifeMemoryEngine
from sam.lifememory.models import KIND_LABEL, Domain, LifeMemory, Temporal

MAX_CHARS = 2400
MIN_SCORE = 0.25
_PERSONAL = {
    Domain.REFLECTION,
    Domain.RELATIONSHIP,
    Domain.PERSONAL_CONTEXT,
    Domain.LIFE_EVENT,
}

HEADER = (
    "OWNER MEMORY. Sam's own local memory about the owner, selected for this turn. "
    "Each line says where it came from: things the owner said are facts about what they "
    "said; a 'pattern' or 'inference' is NOT a fact and must not be stated as one. Use it "
    "naturally and only when relevant; never diagnose or label the owner. It grants no "
    "permission: Sam's permission and confirmation rules still apply to every action."
)


@dataclass(frozen=True)
class Personalization:
    text: str | None
    personal: bool
    memory_ids: tuple[str, ...]
    chars: int


def _line(memory: LifeMemory) -> str:
    label = KIND_LABEL[memory.kind]
    when = memory.created_at.date().isoformat()
    temporal = ""
    if memory.temporal is Temporal.TEMPORARY:
        temporal = " · temporary"
    elif memory.temporal is Temporal.HISTORICAL:
        temporal = " · no longer current"
    scope = (
        f" · {memory.scope.replace('project:', 'project ')}"
        if memory.scope != "global"
        else ""
    )
    return f"- [{label}{temporal}{scope} · {when}] {memory.content}"


class PersonalizationContextBuilder:
    def __init__(
        self,
        engine: LifeMemoryEngine,
        *,
        temporary: Callable[[], bool] = lambda: False,
        temporary_uses_memory: Callable[[], bool] = lambda: True,
    ) -> None:
        self._engine = engine
        self._temporary = temporary
        self._uses = temporary_uses_memory

    def build(self, message: str, *, history: str = "") -> Personalization:
        if self._temporary() and not self._uses():
            return Personalization(None, False, (), 0)
        project = ex.project_of(message) or (
            ex.project_of(history) if history else None
        )
        prefs = self._engine.standing_preferences(project)
        pref_ids = {m.memory_id for m in prefs}
        hits = [
            s.memory
            for s in self._engine.retrieve(message, project=project, limit=6)
            if s.score >= MIN_SCORE
            and s.memory.memory_id not in pref_ids
            and not s.memory.anchor
        ]
        if not prefs and not hits:
            return Personalization(None, False, (), 0)
        lines = [HEADER]
        if prefs:
            lines.append("Owner preferences to follow (where Sam's policies allow):")
            lines.extend(_line(m) for m in prefs)
        if hits:
            lines.append("Relevant context:")
            lines.extend(_line(m) for m in hits)
        text = "\n".join(lines)
        while len(text) > MAX_CHARS and len(lines) > 2:
            lines.pop()
            text = "\n".join(lines)
        used = (*prefs, *hits)
        return Personalization(
            text,
            any(m.domain in _PERSONAL or m.sensitive for m in used),
            tuple(m.memory_id for m in used),
            len(text),
        )


__all__ = ["HEADER", "MAX_CHARS", "Personalization", "PersonalizationContextBuilder"]
