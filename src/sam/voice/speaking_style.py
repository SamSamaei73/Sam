"""How Sam talks out loud: a fixed, reviewed voice-response style policy and a
deterministic speech-text cleaner.

Voice turns get ``VOICE_STYLE`` as trusted context (short, conversational,
no Markdown/URLs/citation syntax). Whatever the model still produces is
cleaned by ``spoken_text`` before it reaches any TTS voice: Markdown symbols,
code fences, URLs and ``[S1]``-style citation tags are never read aloud.
Text/History keep the full reply and the exact citations.
"""

from __future__ import annotations

import re
import unicodedata

VOICE_STYLE = (
    "You are speaking out loud in a live voice conversation. Answer the way a "
    "thoughtful person talks: natural, warm and concise, usually one to three "
    "short sentences unless the owner asks for detail. Use contractions where "
    "natural. Never use Markdown, bullet points, headings, tables, emoji or "
    "code formatting. Don't read out URLs, file paths or citation tags; if you "
    "used the owner's documents, say so naturally, for example 'According to "
    "the paper you added, ...'. Avoid long lists: give the key point and offer "
    "more. Don't start by repeating the question."
)

_FENCE = re.compile(r"```.*?```", re.S)
_URL = re.compile(r"\b(?:https?://|www\.)\S+", re.I)
_CITE = re.compile(r"\s*\[S\d{1,2}\]")
_LINK = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_INLINE_CODE = re.compile(r"`([^`]*)`")
_BULLET = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+", re.M)
_HEADING = re.compile(r"^\s*#{1,6}\s*", re.M)
_EMPHASIS = re.compile(r"(\*\*|__|\*|_|~~)(?=\S)(.+?)(?<=\S)\1")
_TABLE_RULE = re.compile(r"^\s*\|?[\s:|-]{3,}\|?\s*$", re.M)


def spoken_text(reply: str) -> str:
    text = _FENCE.sub(" ", reply)
    text = _LINK.sub(r"\1", text)
    text = _URL.sub("", text)
    text = _CITE.sub("", text)
    text = _TABLE_RULE.sub("", text)
    text = _HEADING.sub("", text)
    text = _INLINE_CODE.sub(r"\1", text)
    for _ in range(2):
        text = _EMPHASIS.sub(r"\2", text)
    lines = [
        stripped
        for line in text.splitlines()
        if (stripped := _BULLET.sub("", line).replace("|", ", ").strip(" ,"))
    ]
    # A pause between list items/lines: end every line but the last cleanly.
    text = " ".join(
        line if index == len(lines) - 1 or line[-1] in ".!?…:;،؟" else line + "."
        for index, line in enumerate(lines)
    )
    text = re.sub(r"[*#>]+", " ", text)
    text = normalize_persian(text)
    text = re.sub(r"\s{2,}", " ", text)
    text = re.sub(r"\s+([.,!?;:،؛؟])", r"\1", text)
    return text.strip()


# --------------------------------------------------------------------- #
# Persian (fa-IR): normalisation, numbers, language routing
# --------------------------------------------------------------------- #

_ARABIC_TO_PERSIAN = str.maketrans(
    {
        "\u064a": "\u06cc",  # Arabic yeh -> Persian yeh
        "\u0649": "\u06cc",  # alef maksura -> Persian yeh
        "\u0643": "\u06a9",  # Arabic kaf -> Persian keheh
        "\u0640": None,  # tatweel (kashida) carries no sound
        "\u200b": None,  # zero-width space
        "\ufeff": None,
        "\u200e": None,  # bidi marks/embeddings/isolates: display only
        "\u200f": None,
        "\u202a": None,
        "\u202b": None,
        "\u202c": None,
        "\u202d": None,
        "\u202e": None,
        "\u2066": None,
        "\u2067": None,
        "\u2068": None,
        "\u2069": None,
    }
)
_PERSIAN_LETTER = re.compile(r"[\u0600-\u06ff\ufb50-\ufdff\ufe70-\ufeff]")
_LATIN_LETTER = re.compile(r"[A-Za-z]")


def normalize_persian(text: str) -> str:
    """Unicode clean-up that never changes meaning: NFC, Arabic ي/ك/ى to
    Persian ی/ک, no tatweel or invisible bidi controls, one ZWNJ at most and
    never next to a space (a stray ZWNJ splits a word for some engines)."""

    if not _PERSIAN_LETTER.search(text) and not any(
        "\u200b" <= c <= "\u206f" for c in text
    ):
        return text
    text = unicodedata.normalize("NFC", text).translate(_ARABIC_TO_PERSIAN)
    text = re.sub("\u200c{2,}", "\u200c", text)
    text = re.sub(r"[\s\u200c]*\s[\s\u200c]*", " ", text)
    return re.sub(r"^\u200c+|\u200c+$", "", text)


def speech_language(text: str, default: str = "en") -> str:
    """The language a phrase must be SPOKEN in, from its script: Persian
    letters outnumbering Latin ones mean Persian (an English product name
    inside a Persian sentence stays in the Persian voice)."""

    persian = len(_PERSIAN_LETTER.findall(text))
    latin = len(_LATIN_LETTER.findall(text))
    if persian == 0 and latin == 0:
        return default
    return "fa" if persian >= latin else "en"


def split_by_language(text: str, default: str = "en") -> list[tuple[str, str]]:
    """Split only where the language really changes, at sentence boundaries;
    adjacent sentences in the same language stay one natural phrase."""

    runs: list[tuple[str, str]] = []
    for sentence in re.split(r"(?<=[.!?…؟؛])\s+", text.strip()):
        if not sentence:
            continue
        language = speech_language(sentence, default)
        if runs and runs[-1][0] == language:
            runs[-1] = (language, f"{runs[-1][1]} {sentence}")
        else:
            runs.append((language, sentence))
    return runs


_ONES = ("", "یک", "دو", "سه", "چهار", "پنج", "شش", "هفت", "هشت", "نه")
_TEENS = (
    "ده",
    "یازده",
    "دوازده",
    "سیزده",
    "چهارده",
    "پانزده",
    "شانزده",
    "هفده",
    "هجده",
    "نوزده",
)
_TENS = ("", "", "بیست", "سی", "چهل", "پنجاه", "شصت", "هفتاد", "هشتاد", "نود")
_HUNDREDS = (
    "",
    "صد",
    "دویست",
    "سیصد",
    "چهارصد",
    "پانصد",
    "ششصد",
    "هفتصد",
    "هشتصد",
    "نهصد",
)
_SCALES = ("", "هزار", "میلیون", "میلیارد", "تریلیون")
_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
_NUMBER = re.compile(
    r"(?<![\w.])([0-9۰-۹٠-٩]{1,3}(?:[,٬][0-9۰-۹٠-٩]{3})+|[0-9۰-۹٠-٩]{1,15})"
    r"(?:[.٫]([0-9۰-۹٠-٩]{1,6}))?(\s*[%٪])?(?![\w])"
)


def _under_thousand(n: int) -> str:
    parts = []
    hundreds, rest = divmod(n, 100)
    if hundreds:
        parts.append(_HUNDREDS[hundreds])
    if 10 <= rest < 20:
        parts.append(_TEENS[rest - 10])
    else:
        tens, ones = divmod(rest, 10)
        if tens:
            parts.append(_TENS[tens])
        if ones:
            parts.append(_ONES[ones])
    return " و ".join(parts)


def persian_number_words(n: int) -> str:
    """Integer to spoken Persian: 1403 -> هزار و چهارصد و سه."""

    if n == 0:
        return "صفر"
    if n < 0:
        return "منفی " + persian_number_words(-n)
    groups = []
    scale = 0
    while n and scale < len(_SCALES):
        n, group = divmod(n, 1000)
        if group:
            words = _under_thousand(group)
            if scale == 1 and group == 1:
                words = ""  # "هزار", not "یک هزار"
            groups.append(" ".join(w for w in (words, _SCALES[scale]) if w))
        scale += 1
    return " و ".join(reversed(groups))


def persian_numbers(text: str) -> str:
    """Spell numbers in a Persian phrase as Persian words (digits are not
    reliably pronounced by every engine): ۲۵٪ -> بیست و پنج درصد."""

    def spoken(match: re.Match[str]) -> str:
        whole = int(match.group(1).translate(_DIGITS).replace(",", "").replace("٬", ""))
        words = persian_number_words(whole)
        if match.group(2):
            fraction = match.group(2).translate(_DIGITS)
            words += " ممیز " + persian_number_words(int(fraction))
        if match.group(3):
            words += " درصد"
        return words

    return _NUMBER.sub(spoken, text)


def prepare_for_voice(text: str, language: str) -> str:
    """Final language-specific shaping just before a voice speaks it."""

    if language == "fa":
        return persian_numbers(normalize_persian(text))
    return text


_BOUNDARY = re.compile(r"(?<=[.!?…؟؛])[\"')\]»]*\s+")
MIN_PHRASE = 24
MAX_PHRASE = 260


class PhraseBuffer:
    """Accumulates streamed text and releases complete, natural phrases.

    A phrase ends at sentence punctuation followed by whitespace, once it is
    at least ``MIN_PHRASE`` characters (so "Dr. Smith" or "e.g. this" rarely
    split mid-thought). A very long run without punctuation is released at a
    comma/semicolon, else a space, near ``MAX_PHRASE``. ``flush`` returns the
    rest at the end of the stream. Code fences are held back entirely.
    """

    def __init__(self) -> None:
        self._text = ""

    def feed(self, delta: str) -> list[str]:
        self._text += delta
        out: list[str] = []
        for _ in range(1 + len(self._text) // MIN_PHRASE):  # bounded
            if self._text.count("```") % 2 == 1:
                break  # inside a code block: wait for it to close
            cut = None
            for match in _BOUNDARY.finditer(self._text):
                if match.start() >= MIN_PHRASE:
                    cut = match.end()
                    break
            if cut is None and len(self._text) > MAX_PHRASE:
                window = self._text[:MAX_PHRASE]
                soft = max(
                    window.rfind(", "),
                    window.rfind("; "),
                    window.rfind("، "),
                    window.rfind("؛ "),
                )
                cut = soft + 2 if soft > MIN_PHRASE else window.rfind(" ") + 1
                if cut <= 0:
                    cut = MAX_PHRASE
            if cut is None:
                break
            phrase, self._text = self._text[:cut], self._text[cut:]
            if phrase.strip():
                out.append(phrase.strip())
        return out

    def flush(self) -> str:
        rest, self._text = self._text.strip(), ""
        return rest


__all__ = [
    "VOICE_STYLE",
    "PhraseBuffer",
    "normalize_persian",
    "persian_number_words",
    "persian_numbers",
    "prepare_for_voice",
    "speech_language",
    "split_by_language",
    "spoken_text",
]
