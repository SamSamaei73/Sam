"""The language lock: Sam converses in English and Persian only, by default.

This is trusted runtime state and logic, not a prompt. It governs:

* speech recognition: language detection may only choose an allowed language,
  and a low-confidence choice keeps the current conversation language
  (``choose_stt_language``);
* the response language: sticky per conversation, with script evidence and a
  fixed fallback order (``sam.language.policy.LanguagePolicy.resolve``);
* explicit owner requests ("speak Turkish", "به ترکی حرف بزن"), which enable
  one extra language for the CURRENT conversation only
  (``explicit_request``);
* speech output: a reply written in a language that is not active is never
  handed to a voice (``reply_violation``).

Language is presentation, never authorization: nothing here can change a
permission, a confirmation, a principal or a scope.
"""

from __future__ import annotations

import re
import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from sam.language.catalog import LANGUAGE_NAMES

DEFAULT_ALLOWED: frozenset[str] = frozenset({"en", "fa"})
# Share of the allowed-language detection mass the winner needs before Sam
# switches away from the current conversation language.
STT_SWITCH_CONFIDENCE = 0.80
# Fewer words than this never switch the conversation language on their own.
MIN_SWITCH_WORDS = 3

# --------------------------------------------------------------- explicit

_PERSIAN_NAMES: dict[str, str] = {
    "انگلیسی": "en",
    "فارسی": "fa",
    "ترکی": "tr",
    "ترکی استانبولی": "tr",
    "عربی": "ar",
    "فرانسوی": "fr",
    "فرانسه": "fr",
    "آلمانی": "de",
    "اسپانیایی": "es",
    "ایتالیایی": "it",
    "روسی": "ru",
    "ژاپنی": "ja",
    "چینی": "zh",
    "کره‌ای": "ko",
    "هندی": "hi",
    "اردو": "ur",
    "پرتغالی": "pt",
    "هلندی": "nl",
}
_ENGLISH_NAMES: dict[str, str] = {
    **{name.lower(): code for code, name in LANGUAGE_NAMES.items()},
    "farsi": "fa",
}
_EN_VERBS = r"(?:speak|talk|answer|reply|respond|switch(?:\s+to)?|use|continue)"
_EN_REQUEST = re.compile(
    rf"\b{_EN_VERBS}\s+(?:to\s+me\s+)?(?:in\s+|with\s+)?(?P<name>[a-z]+(?:\s+[a-z]+)?)\b",
    re.IGNORECASE,
)
_FA_REQUEST = re.compile(
    r"(?:به|با)\s+(?:زبان\s+)?(?P<name>[\u0600-\u06FF\u200c]+(?:\s+استانبولی)?)\s+"
    r"(?:صحبت|حرف|جواب|پاسخ|ادامه)"
)


def explicit_request(text: str) -> str | None:
    """The language the owner explicitly asked for in ``text``, if any.

    Only an explicit instruction counts ("speak Turkish", "use French for
    this conversation", "به ترکی حرف بزن"). Mentioning a language, or text
    that merely IS in a language, never does.
    """

    if not text or len(text) > 400:
        return None
    for match in _EN_REQUEST.finditer(text):
        words = match.group("name").lower().split()
        for candidate in (" ".join(words), words[0]):
            code = _ENGLISH_NAMES.get(candidate)
            if code is not None:
                return code
    fa_match = _FA_REQUEST.search(text)
    if fa_match is not None:
        name = fa_match.group("name").replace("\u200c", "").strip()
        for key, code in _PERSIAN_NAMES.items():
            if name == key.replace("\u200c", ""):
                return code
    return None


# ----------------------------------------------------------- reply guard

_TURKISH_LETTERS = set("ğĞşŞıİ")
_OTHER_LATIN_LETTERS = set("çÇöÖüÜäÄßéÉèÈêÊàÀâÂñÑáÁíÍóÓúÚãÃõÕœŒ")
_STOPWORDS: dict[str, frozenset[str]] = {
    "en": frozenset(
        (
            "the and is are you to of a in it that "
            "for on with this can i we your not be have"
        ).split()
    ),
    "tr": frozenset(
        (
            "ve bir bu için ile de da mi ne "
            "çok ben sen var yok olarak gibi ama şimdi nasıl"
        ).split()
    ),
    "es": frozenset(
        ("el la los las que y en un una es por para con no lo su pero como más").split()
    ),
    "fr": frozenset(
        (
            "le la les et est un une des du que pour pas je vous avec dans ce il qui"
        ).split()
    ),
    "de": frozenset(
        (
            "der die das und ist nicht ein eine ich sie mit auf zu den es sich auch"
        ).split()
    ),
    "it": frozenset(
        ("il che di la per non un una sono con del gli lo della questo ma").split()
    ),
    "pt": frozenset(
        ("o os as que e em um uma não para com do da mas você está isso").split()
    ),
}
_PERSIAN_LETTERS = set("پچژگ")
_PERSIAN_WORDS = frozenset("است را این که می‌کنم هست برای من تو شما چه نه".split())
_ARABIC_LETTERS = set("ةىإأؤ")
_ARABIC_WORDS = frozenset(
    "في على هذا هذه التي الذي إلى من عن كان هو هي أن لا ما".split()
)


def _latin_language(text: str) -> str | None:
    words = re.findall(r"[^\W\d_]+", text.lower())
    if len(words) < 4:
        return None
    letters = [c for c in text if c.isalpha()]
    if letters and sum(c in _TURKISH_LETTERS for c in letters) / len(letters) > 0.015:
        return "tr"
    counts = {
        code: sum(w in vocab for w in words) for code, vocab in _STOPWORDS.items()
    }
    best = max(counts, key=lambda code: counts[code])
    if best != "en" and counts[best] >= 3 and counts[best] >= 2 * counts["en"]:
        return best
    if (
        counts["en"] == 0
        and letters
        and sum(c in _OTHER_LATIN_LETTERS for c in letters) / len(letters) > 0.03
    ):
        return "other"
    return "en"


def _arabic_script_language(text: str) -> str | None:
    words = text.split()
    if len(words) < 4:
        return None
    persian = sum(c in _PERSIAN_LETTERS for c in text) + 2 * sum(
        w in _PERSIAN_WORDS for w in words
    )
    arabic = (
        sum(c in _ARABIC_LETTERS for c in text)
        + 2 * sum(w in _ARABIC_WORDS for w in words)
        + 2 * sum(w.startswith("ال") and len(w) > 3 for w in words)
    )
    if arabic >= 4 and arabic > 2 * persian:
        return "ar"
    return "fa"


def written_language(text: str) -> str | None:
    """Best-effort language a reply is WRITTEN in (``en``, ``fa``, another
    code, ``other``), or ``None`` when the text is too short to tell."""

    arabic_script = sum(1 for c in text if "\u0600" <= c <= "\u06ff")
    latin = sum(1 for c in text if c.isalpha() and c.isascii())
    if arabic_script == 0 and latin == 0:
        return None
    if arabic_script >= latin:
        return _arabic_script_language(text)
    return _latin_language(text)


def correction_note(language: str | None) -> str:
    """Trusted runtime note appended for the ONE regeneration after a reply
    slipped out of the active language (any provider: Claude, Qwen, Llama)."""

    name = LANGUAGE_NAMES.get(language or "en", "English")
    return (
        f"\n\n[Sam runtime: your previous reply was not in {name}. "
        f"Reply only in {name}.]"
    )


def language_slip_reply(language: str | None) -> str:
    return (
        "پاسخ به زبان مجاز تولید نشد. لطفاً دوباره بپرسید."
        if language == "fa"
        else "I couldn't produce that answer in English. Please ask again."
    )


def reply_violation(text: str, allowed: Iterable[str]) -> bool:
    """True when ``text`` is clearly written in a language that is not allowed.

    English inside Persian (and Persian inside English) is code-switching,
    not a violation; short fragments are never judged.
    """

    allowed_set = frozenset(allowed)
    detected = written_language(text)
    if detected is None or detected in allowed_set:
        return False
    return not (detected == "other" and allowed_set - DEFAULT_ALLOWED)


# ------------------------------------------------------------------ state


@dataclass(frozen=True)
class LanguageState:
    conversation_language: str | None
    last_owner_language: str | None
    temporary_language: str | None

    @property
    def current(self) -> str | None:
        return self.conversation_language or self.last_owner_language


class LanguageLock:
    """Process-memory conversation language state for the single owner.

    ``allow_temporary`` reads the owner's trusted setting. Nothing a model,
    a document or a tool returns can call into this object.
    """

    def __init__(self, allow_temporary: Callable[[], bool] = lambda: True) -> None:
        self._allow_temporary = allow_temporary
        self._lock = threading.Lock()
        self._conversation: str | None = None
        self._last_owner: str | None = None
        self._temporary: str | None = None

    def state(self) -> LanguageState:
        with self._lock:
            return LanguageState(self._conversation, self._last_owner, self._temporary)

    def allowed(self) -> frozenset[str]:
        with self._lock:
            extra = {self._temporary} if self._temporary else set()
        return DEFAULT_ALLOWED | extra

    def temporary_allowed(self) -> bool:
        try:
            return bool(self._allow_temporary())
        except Exception:
            return False

    def begin_conversation(self) -> None:
        """A new conversation returns to the English/Persian policy."""
        with self._lock:
            self._conversation = None
            self._temporary = None

    def commit(self, language: str, *, temporary: str | None = None) -> None:
        """Record the language a completed owner turn was answered in."""
        with self._lock:
            if temporary is not None:
                self._temporary = temporary
            if language in DEFAULT_ALLOWED or language == self._temporary:
                self._conversation = language
            if language in DEFAULT_ALLOWED:
                self._last_owner = language
                if temporary is None and language != self._temporary:
                    # Explicitly switching back to English/Persian ends the
                    # temporary language for this conversation.
                    self._temporary = None

    def choose_stt_language(
        self, probabilities: Iterable[tuple[str, float]]
    ) -> tuple[str, float]:
        """Pick the recognition language among ALLOWED languages only.

        A winner below ``STT_SWITCH_CONFIDENCE`` of the allowed mass never
        replaces the current conversation language.
        """

        allowed = self.allowed()
        scores = {
            code: float(p) for code, p in probabilities if code in allowed and p >= 0
        }
        current = self.state().current
        total = sum(scores.values())
        if total <= 0:
            fallback = current if current in allowed else "en"
            return fallback, 0.0
        winner = max(scores, key=lambda code: scores[code])
        share = scores[winner] / total
        if current in allowed and winner != current and share < STT_SWITCH_CONFIDENCE:
            return current, scores.get(current, 0.0) / total
        return winner, share


__all__ = [
    "DEFAULT_ALLOWED",
    "MIN_SWITCH_WORDS",
    "STT_SWITCH_CONFIDENCE",
    "LanguageLock",
    "LanguageState",
    "explicit_request",
    "reply_violation",
    "written_language",
]
