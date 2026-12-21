"""Privacy policy for Personal Life Memory: fail closed.

* Secrets (passwords, API keys, tokens, one-time codes, private keys) are
  never stored, explicit request or not.
* Temporary conversation: nothing new is stored.
* Personal Reflection Memory OFF: feelings/personal reflections are not
  learned passively (an explicit "remember this" is still the owner's choice).
* No diagnosis, no personality label: health/diagnostic labels are never
  learned passively, and Sam's own inferences may not carry them at all.
"""

from __future__ import annotations

import re

from sam.lifememory.extract import health_label
from sam.lifememory.models import Candidate, Domain, Kind
from sam.memory.sanitization import looks_like_secret

_SECRETISH = re.compile(
    r"\b(?:password|passcode|passwd|pass\s*phrase|pin(?:\s+code)?\s+is|one[-\s]?time\s+(?:code|password)|"
    r"otp|verification\s+code|security\s+code|2fa\s+code|auth(?:entication)?\s+code|api[-_\s]?key|"
    r"secret\s+key|access\s+token|refresh\s+token|bearer|private\s+key|seed\s+phrase|recovery\s+phrase|"
    r"mnemonic|ssh-rsa|ssh-ed25519|card\s+number|cvv|iban|sort\s+code|routing\s+number|"
    r"social\s+security|passport\s+number)\b"
    r"|-----BEGIN [A-Z ]*KEY-----|\bsk-[A-Za-z0-9_-]{12,}|\bgh[pousr]_[A-Za-z0-9]{20,}"
    r"|\bAKIA[0-9A-Z]{16}\b|\b(?:code|pin)\s*(?:is|:)?\s*\d{4,8}\b|\b\d{13,19}\b"
    r"|رمز\s*عبور|پسورد|کد\s*تایید|رمز\s*یکبار",
    re.IGNORECASE,
)
_TRAIT = re.compile(
    r"\b(?:is|are)\s+(?:an?\s+)?(?:angry|lazy|anxious|depressed|unstable|crazy|toxic|weak|stupid)"
    r"(?:\s+person)?\b",
    re.IGNORECASE,
)


def secret_like(text: str) -> bool:
    return bool(_SECRETISH.search(text)) or looks_like_secret(text)


def decide(candidate: Candidate, *, reflection_enabled: bool) -> str | None:
    """None = may be stored; otherwise a content-free reason code."""

    text = candidate.content
    if secret_like(text):
        return "secret_like_content"
    if len(text.strip()) < 3:
        return "too_short"
    if candidate.kind in (Kind.SAM_INFERENCE, Kind.OBSERVED_PATTERN) and (
        health_label(text) or _TRAIT.search(text)
    ):
        return "no_personality_labels"
    if not candidate.explicit and health_label(text):
        return "no_passive_health_labels"
    if (candidate.domain is Domain.REFLECTION or candidate.sensitive) and not (
        candidate.explicit or reflection_enabled
    ):
        return "reflection_memory_off"
    return None


__all__ = ["decide", "secret_like"]
