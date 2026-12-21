"""The owner's improvement requests ("Sam, improve your Persian voice",
"add support for …", "I want you to be able to …").

Trusted code opens a PROPOSAL in the SelfImprovementEngine and says so; it
never runs a command, edits a file or changes a setting. A capability gap is
answered with what Sam has today and the proposal, not a generic "I can't".
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from sam.improvement.catalog import CapabilityCatalog, CapState
from sam.improvement.engine import SelfImprovementEngine

_IMPROVE = re.compile(
    r"^\s*(?:sam[,،]?\s*)?(?:please\s+|can\s+you\s+|could\s+you\s+)?"
    r"(?:improve|make\s+(?:your|the)\s+.+?\s+better|add\s+support\s+for|"
    r"i\s+want\s+you\s+to\s+be\s+able\s+to|learn\s+to)\s+(?P<what>.{3,200}?)[.!?]?\s*$",
    re.IGNORECASE,
)
_IMPROVE_FA = re.compile(
    r"(?P<what>.{3,160}?)\s*(?:رو|را)\s*(?:بهتر\s*کن|درست\s*کن|بهبود\s*بده)\s*$"
)

_STATE = {
    CapState.AVAILABLE: ("available", "فعال"),
    CapState.PARTIAL: ("partly available", "تا حدی فعال"),
    CapState.NEEDS_CONFIGURATION: ("available once configured", "بعد از تنظیم فعال"),
    CapState.UNAVAILABLE: ("not available yet", "هنوز در دسترس نیست"),
}


@dataclass(frozen=True)
class ImprovementReply:
    reply: str
    proposal_id: str


class ImprovementCommands:
    def __init__(
        self, engine: SelfImprovementEngine, catalog: CapabilityCatalog
    ) -> None:
        self._engine = engine
        self._catalog = catalog

    def handle(self, message: str, language: str) -> ImprovementReply | None:
        match = _IMPROVE.match(message) or _IMPROVE_FA.search(message.strip())
        if not match:
            return None
        what = match.group("what").strip()
        capability = self._catalog.match(what)
        addressed = re.match(r"^\s*sam[,،]", message, re.IGNORECASE) or re.search(
            r"\b(?:your|yourself|sam'?s)\b|خودت|سام", message, re.IGNORECASE
        )
        if not addressed and capability is None:
            return None  # an ordinary task ("improve this paragraph"), not about Sam
        area = capability.area if capability else "general"
        proposal = self._engine.propose(
            f"Improve {what}", area, "owner_request", {"request": what[:300]}
        )
        lessons = len(proposal.detail.get("related_lessons", []))
        if language == "fa":
            state = f" (الان: {_STATE[capability.state][1]})" if capability else ""
            reply = (
                f"یه پیشنهاد بهبود باز کردم: «{what}»{state}. "
                "مراحلش: بررسی، پیاده‌سازی روی شاخه‌ی توسعه، تست، تست امنیتی، ساخت، تأیید و ثبت. "
                "تغییر بخش‌های امنیتی بدون بررسی خودت انجام نمی‌شه."
            )
        else:
            state = (
                f" (today: {_STATE[capability.state][0]}: {capability.detail})"
                if capability
                else ""
            )
            reply = (
                f"I've opened an improvement proposal: “{what}”{state}. It goes through the "
                "development workflow: investigate, implement on a development branch, test, "
                "security regression, build, verify, checkpoint. Anything touching security-critical "
                "code waits for your review."
            )
            if lessons:
                reply += (
                    f" I found {lessons} related engineering lesson(s) to start from."
                )
        return ImprovementReply(reply, proposal.proposal_id)


__all__ = ["ImprovementCommands", "ImprovementReply"]
