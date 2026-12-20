"""tiny-ava: Sam's LOCAL, offline neural voice for Persian (and English).

* Model: ``mehdi-hf/tiny-ava`` v2 (8.2M params, 24 kHz). Weights CC BY 4.0;
  attribution "Powered by tiny-ava (Mehdi Allahyari / OncillaAI)" is shown in
  Settings → Sam Voice. Persian G2P: ``persian-g2p-tiny`` (MIT, ByT5 int8
  ONNX). English lexicon from the Apache-2.0 tiny-ava repository.
* Sam ships the **Mana** voice (trained on the CC0 Mana-TTS studio
  recordings) and **Maya** (English, CC BY 4.0 tiny-voca data). Parisa is
  NOT offered: its training-data licence is not stated.
* Files come only from ``TINY_AVA_MODEL``: one Hugging Face repository at a
  fixed commit, every file pinned by size and SHA-256 and verified before it
  is loaded. Loading is ONNX only (onnxruntime, already bundled): no pickle,
  no ``trust_remote_code``, no PyTorch, no espeak.
* Text never leaves the Mac; nothing is logged. Input length is bounded and
  long text is synthesized sentence by sentence.

The text front end is a faithful port of the reference browser worker
(``demo/worker.js`` at commit ``32c6b378``): normalisation, punctuation
chunks, Persian/English spans, ByT5 greedy G2P, the repr1→IPA table, ezafe
stress and the 84-symbol inventory.
"""

from __future__ import annotations

import io
import json
import re
import unicodedata
import wave
from pathlib import Path
from threading import RLock
from typing import Any

from sam.voice_local.registry import (
    ModelFile,
    TrustedModel,
    default_model_root,
    model_dir,
    verify_model,
)

TINY_AVA_MODEL = TrustedModel(
    "tts-tiny-ava",
    "spaces/mehdi-hf/tiny-ava-demo",
    "32c6b37876370eb3bab73c77fbfb81e54b2c4b48",
    "CC-BY-4.0 (tiny-ava weights), MIT (persian-g2p-tiny)",
    (
        ModelFile(
            "assets/tiny-ava-v2.onnx",
            "ee49d4f51882cd7acbcd28ce7ace570e47897018d03db410b6b883bcc818bed2",
            36_034_045,
        ),
        ModelFile(
            "assets/tiny-ava-v2.json",
            "a7dbdd2752ca4052431d2bd4bfb710f0decc8095b435c78893f8a0f64e70ea8c",
            1_146,
        ),
        ModelFile(
            "assets/g2p/g2p_encoder.onnx",
            "aa22db88525e657f1c1d44ba55ebb1e7e08d8693dcc6a5a22a5c053b518a600f",
            3_459_754,
        ),
        ModelFile(
            "assets/g2p/g2p_decoder.onnx",
            "8d6635098a78d9c3c6af4fb0d01f7b6a5f3d4396fc10b0e61959b384c237a4bc",
            5_305_604,
        ),
        ModelFile(
            "assets/lexicon_en.tsv",
            "3fc930345c6b3cabc533981c4b212fa309eec83913fcdbd42919338270d64b06",
            3_454_357,
        ),
    ),
)
ATTRIBUTION = "Powered by tiny-ava (Mehdi Allahyari / OncillaAI), CC BY 4.0"
SAMPLE_RATE = 24_000
# Shipped voices -> model speaker ids (from tiny-ava-v2.json "voices").
VOICES: dict[str, int] = {"mana": 2, "maya": 3}
VOICE_LANGUAGE = {"mana": "fa", "maya": "en"}
MAX_TEXT = 2_000
MAX_CLAUSE_BYTES = 240
MAX_G2P_STEPS = 256
MAX_TOKENS = 512
_PEAK = 0.99

_R2I = {
    "a": "a", "A": "ɑ", "e": "e", "o": "o", "i": "i", "u": "u",
    "p": "p", "b": "b", "t": "t", "d": "d", "k": "k", "g": "ɡ", "q": "q",
    "?": "ʔ", "f": "f", "v": "v", "s": "s", "z": "z", "S": "ʃ", "Z": "ʒ",
    ";": "ʒ", "x": "x", "h": "h", "C": "tʃ", "j": "dʒ", "m": "m", "n": "n",
    "l": "l", "r": "r", "y": "j",
}  # fmt: skip
_CHAR_MAP = str.maketrans(
    {
        "\u064a": "\u06cc", "\u0649": "\u06cc", "\u0643": "\u06a9",
        "\u0629": "\u0647", "\u06c0": "\u0647", "\u0623": "\u0627",
        "\u0625": "\u0627", "\u0671": "\u0627", "\u0640": None, "\u200b": None,
        "\u200d": None, "\ufeff": None, "\u00a0": " ", "،": ",", "؟": "?",
        "؛": ";", "«": '"', "»": '"', "‘": "'", "’": "'", "“": '"', "”": '"',
        "–": "—", "―": "—",
    }
)  # fmt: skip
_EN_LETTERS = {
    "a": "ˈeɪ", "b": "b ˈiː", "c": "s ˈiː", "d": "d ˈiː", "e": "ˈiː",
    "f": "ˈɛ f", "g": "dʒ ˈiː", "h": "ˈeɪ tʃ", "i": "ˈaɪ", "j": "dʒ ˈeɪ",
    "k": "k ˈeɪ", "l": "ˈɛ l", "m": "ˈɛ m", "n": "ˈɛ n", "o": "ˈoʊ",
    "p": "p ˈiː", "q": "k j ˈuː", "r": "ˈɑːɹ", "s": "ˈɛ s", "t": "t ˈiː",
    "u": "j ˈuː", "v": "v ˈiː", "w": "d ˈʌ b əl j uː", "x": "ˈɛ k s",
    "y": "w ˈaɪ", "z": "z ˈiː",
}  # fmt: skip
_EN_FALLBACK = {
    "a": "æ", "b": "b", "c": "k", "d": "d", "e": "ɛ", "f": "f", "g": "ɡ",
    "h": "h", "i": "ɪ", "j": "dʒ", "k": "k", "l": "l", "m": "m", "n": "n",
    "o": "ɑː", "p": "p", "q": "k", "r": "ɹ", "s": "s", "t": "t", "u": "ʌ",
    "v": "v", "w": "w", "x": "k s", "y": "j", "z": "z",
}  # fmt: skip
_EN_DIGRAPHS = (
    ("tion", "ʃ ə n"), ("ch", "tʃ"), ("sh", "ʃ"), ("th", "θ"), ("ph", "f"),
    ("ng", "ŋ"), ("ee", "iː"), ("ea", "iː"), ("oo", "uː"), ("ou", "aʊ"),
    ("ow", "aʊ"), ("ai", "eɪ"), ("ay", "eɪ"), ("ck", "k"),
)  # fmt: skip
_ACRONYMS = {"AI", "UI", "UX", "ID", "OS", "TV", "PC", "OK", "FT"}
_FA = re.compile(r"[\u0600-\u06ff]")
_EN = re.compile(r"[A-Za-z]")


class TinyAvaUnavailable(RuntimeError):
    pass


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFC", text).translate(_CHAR_MAP)
    text = re.sub(r"[\u064b-\u064d\u0652-\u065f\u0670]", "", text)
    text = re.sub(r"\.{3,}", "…", text)
    text = re.sub(r"-{2,}|\s-\s", "—", text)
    text = re.sub(r"\u200c+", "\u200c", text)
    text = re.sub(r"\s+\u200c|\u200c\s+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def split_sentences(text: str) -> list[str]:
    cleaned = re.sub(r"[\s\ufeff]+", " ", text).strip()
    out: list[str] = []
    for sentence in re.split(r"(?<=[.!؟?…])[\"')\]»]?\s+", cleaned):
        sentence = sentence.strip()
        if not re.search(r"\w", sentence):
            continue
        if len(sentence) <= 95:
            out.append(sentence)
            continue
        clauses = [
            c.strip()
            for c in re.split(r"(?<=[،,؛;:—])\s+", sentence)
            if re.search(r"\w", c)
        ]
        out.extend(clauses if len(clauses) > 1 else [sentence])
    return out


def _ensure_mark(text: str) -> str:
    text = text.strip()
    return text if not text or text[-1] in ".!؟?…،,;؛:" else text + "."


def _language_spans(piece: str) -> list[tuple[str, str]]:
    has_fa, has_en = bool(_FA.search(piece)), bool(_EN.search(piece))
    if not (has_fa and has_en):
        return [("en" if has_en else "fa", piece)]
    spans: list[tuple[str, str]] = []
    current: str | None = None
    buffer: list[str] = []
    for token in piece.split():
        language = (
            "fa" if _FA.search(token) else "en" if _EN.search(token) else current
        ) or "fa"
        if current and language != current:
            spans.append((current, " ".join(buffer)))
            buffer = []
        current = language
        buffer.append(token)
    if buffer and current:
        spans.append((current, " ".join(buffer)))
    return spans


def _bounded_clauses(text: str) -> list[str]:
    """The ByT5 G2P works on bytes: keep each call short (words intact)."""

    if len(text.encode("utf-8")) <= MAX_CLAUSE_BYTES:
        return [text]
    parts: list[str] = []
    current: list[str] = []
    for word in text.split():
        candidate = " ".join([*current, word])
        if current and len(candidate.encode("utf-8")) > MAX_CLAUSE_BYTES:
            parts.append(" ".join(current))
            current = [word]
        else:
            current.append(word)
    if current:
        parts.append(" ".join(current))
    return parts


class TinyAvaEngine:
    """Thread-safe, lazily loaded local synthesizer. ``available`` is True
    only when every pinned file is present and verified."""

    def __init__(self, root: Path | None = None, *, threads: int = 4) -> None:
        self._root = root or default_model_root()
        self._threads = max(1, min(threads, 8))
        self._lock = RLock()
        self._loaded: dict[str, Any] | None = None
        self._verified: bool | None = None

    @property
    def directory(self) -> Path:
        return model_dir(self._root, TINY_AVA_MODEL)

    def available(self) -> bool:
        with self._lock:
            if self._verified is None:
                self._verified = verify_model(self.directory, TINY_AVA_MODEL)
            return self._verified

    def reset(self) -> None:
        with self._lock:
            self._verified = None
            self._loaded = None

    def _load(self) -> dict[str, Any]:
        if self._loaded is not None:
            return self._loaded
        if not self.available():
            raise TinyAvaUnavailable("local voice model is not installed")
        import onnxruntime as ort

        base = self.directory / "assets"
        options = ort.SessionOptions()
        options.intra_op_num_threads = self._threads
        options.inter_op_num_threads = 1
        providers = ["CPUExecutionProvider"]

        def session(name: str) -> Any:
            return ort.InferenceSession(str(base / name), options, providers=providers)

        config = json.loads((base / "tiny-ava-v2.json").read_text("utf-8"))
        symbols = config["symbols"]
        if len(symbols) != 84 or config.get("sample_rate") != SAMPLE_RATE:
            raise TinyAvaUnavailable("unexpected model configuration")
        lexicon: dict[str, str] = {}
        with (base / "lexicon_en.tsv").open(encoding="utf-8") as handle:
            for line in handle:
                word, _, ipa = line.partition("\t")
                if ipa:
                    lexicon[word] = ipa.strip()
        self._loaded = {
            "tts": session("tiny-ava-v2.onnx"),
            "enc": session("g2p/g2p_encoder.onnx"),
            "dec": session("g2p/g2p_decoder.onnx"),
            "ids": {s: i for i, s in enumerate(symbols)},
            "punct": set(symbols[5:17]),
            "phones": set(symbols[17:]),
            "vowels": set(symbols[46:]),
            "lex": lexicon,
        }
        return self._loaded

    # ------------------------------------------------------------ G2P

    def _g2p(self, m: dict[str, Any], clause: str) -> str:
        import numpy as np

        data = clause.encode("utf-8")
        ids = np.array([[b + 3 for b in data] + [1]], dtype=np.int64)
        mask = np.ones_like(ids)
        hidden = m["enc"].run(None, {"input_ids": ids, "attention_mask": mask})[0]
        decoded = [0]
        for _ in range(MAX_G2P_STEPS):
            logits = m["dec"].run(
                None,
                {
                    "decoder_input_ids": np.array([decoded], dtype=np.int64),
                    "encoder_hidden_states": hidden,
                    "encoder_attention_mask": mask,
                },
            )[0]
            token = int(logits[0, -1].argmax())
            if token == 1:
                break
            decoded.append(token)
        raw = bytes(t - 3 for t in decoded[1:] if 3 <= t <= 258)
        return raw.decode("utf-8", "ignore").strip()

    def _persian_words(
        self, m: dict[str, Any], span: str
    ) -> list[list[tuple[str, int]]]:
        words: list[list[tuple[str, int]]] = []
        for clause in _bounded_clauses(span):
            for raw in self._g2p(m, clause).split():
                match = re.match(r"^(.*?)-(ye|e)$", raw)
                stem = (match.group(1) if match and match.group(1) else raw).replace(
                    "-", ""
                )
                ezafe = match.group(2) if match and match.group(1) else ""
                if len(stem) >= 2 and stem[0] == "?" and stem[1] in "aAeoiu":
                    stem = stem[1:]
                phones: list[list[Any]] = []
                i = 0
                while i < len(stem):
                    if stem[i : i + 2] == "zh":
                        phones.append(["ʒ", 0])
                        i += 2
                        continue
                    if stem[i] in _R2I:
                        phones.append([_R2I[stem[i]], 0])
                    i += 1
                for phone in reversed(phones):
                    if phone[0] in m["vowels"]:
                        phone[1] = 1
                        break
                for ch in ezafe:
                    if ch in _R2I:
                        ipa = _R2I[ch]
                        phones.append([ipa, 2 if ipa in m["vowels"] else 0])
                if phones:
                    words.append([(p, s) for p, s in phones])
        return words

    def _english_words(
        self, m: dict[str, Any], span: str
    ) -> list[list[tuple[str, int]]]:
        lex: dict[str, str] = m["lex"]
        words: list[list[tuple[str, int]]] = []
        spaced = re.sub(r"([a-z])([A-Z])", r"\1 \2", span)
        for word in re.findall(r"[A-Za-z]+(?:'[A-Za-z]+)?", spaced):
            low = word.lower()
            ipa = lex.get(low)
            if not ipa:
                if (
                    2 <= len(word) <= 4
                    and word.isupper()
                    and not re.search(r"[AEIOU]", word)
                ) or word in _ACRONYMS:
                    ipa = " ".join(_EN_LETTERS.get(c, "") for c in low).strip()
                elif low.endswith("s") and low[:-1] in lex:
                    ipa = lex[low[:-1]] + " z"
                elif low.endswith("ing") and (low[:-3] in lex or low[:-3] + "e" in lex):
                    ipa = (lex.get(low[:-3]) or lex[low[:-3] + "e"]) + " ɪ ŋ"
                elif low.endswith("ed") and (low[:-2] in lex or low[:-2] + "e" in lex):
                    ipa = (lex.get(low[:-2]) or lex[low[:-2] + "e"]) + " d"
                else:
                    ipa = _english_rules(low)
            units: list[tuple[str, int]] = []
            for unit in ipa.split():
                level = 0
                if unit.startswith("ˈ"):
                    level, unit = 1, unit[1:]
                elif unit.startswith("ˌ"):
                    level, unit = 2, unit[1:]
                if unit in m["phones"]:
                    units.append((unit, level))
            if units:
                words.append(units)
        return words

    def _phonemize(
        self, m: dict[str, Any], sentence: str
    ) -> tuple[list[int], list[int]] | None:
        text = normalize(_ensure_mark(sentence))
        pieces: list[tuple[bool, str]] = []
        start = 0
        for i, ch in enumerate(text):
            if ch not in m["punct"]:
                continue
            prev = text[i - 1] if i else ""
            nxt = text[i + 1] if i + 1 < len(text) else ""
            if ch == "'" and prev.isalnum() and nxt.isalnum():
                continue
            if ch in ".,:" and prev.isdigit() and nxt.isdigit():
                continue
            segment = text[start:i].strip()
            if segment:
                pieces.append((False, segment))
            pieces.append((True, ch))
            start = i + 1
        if text[start:].strip():
            pieces.append((False, text[start:].strip()))
        symbols, stress = ["<bos>"], [0]
        for is_punct, value in pieces:
            if is_punct:
                if symbols[-1] != value:
                    symbols.append(value)
                    stress.append(0)
                continue
            for language, span in _language_spans(value):
                words = (
                    self._persian_words(m, span)
                    if language == "fa"
                    else self._english_words(m, span)
                )
                for word in words:
                    if symbols[-1] in m["phones"]:
                        symbols.append("<sp>")
                        stress.append(0)
                    for phone, level in word:
                        symbols.append(phone)
                        stress.append(level)
        symbols.append("<eos>")
        stress.append(0)
        if not any(s in m["phones"] for s in symbols):
            return None
        symbols, stress = symbols[:MAX_TOKENS], stress[:MAX_TOKENS]
        return [m["ids"][s] for s in symbols], stress

    # ------------------------------------------------------------ audio

    def synthesize(self, text: str, voice: str, speed: float = 1.0) -> bytes:
        """WAV (24 kHz, 16-bit mono) for ``text`` in ``voice``. Raises
        ``TinyAvaUnavailable`` or ``ValueError``; never returns empty audio."""

        import numpy as np

        if voice not in VOICES:
            raise ValueError("voice is not offered")
        if not 0.7 <= speed <= 1.3:
            raise ValueError("speed is out of bounds")
        text = text.strip()
        if not text or len(text) > MAX_TEXT:
            raise ValueError("text length")
        with self._lock:
            m = self._load()
            waves: list[Any] = []
            gap = np.zeros(int(SAMPLE_RATE * 0.12), dtype=np.float32)
            for sentence in split_sentences(text):
                encoded = self._phonemize(m, sentence)
                if encoded is None:
                    continue
                ids, stress = encoded
                audio = m["tts"].run(
                    None,
                    {
                        "tokens": np.array([ids], dtype=np.int64),
                        "stress": np.array([stress], dtype=np.int64),
                        "voice": np.array([VOICES[voice]], dtype=np.int64),
                        "speed": np.array([speed], dtype=np.float32),
                        "pitch_shift": np.array([0.0], dtype=np.float32),
                        "pitch_range": np.array([1.05], dtype=np.float32),
                    },
                )[0]
                if waves:
                    waves.append(gap)
                waves.append(np.asarray(audio, dtype=np.float32).reshape(-1))
        if not waves:
            raise ValueError("nothing pronounceable")
        samples = np.concatenate(waves)
        peak = float(np.abs(samples).max()) if samples.size else 0.0
        if peak > _PEAK:
            samples = samples * (_PEAK / peak)
        pcm = (np.clip(samples, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()
        out = io.BytesIO()
        with wave.open(out, "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(SAMPLE_RATE)
            handle.writeframes(pcm)
        return out.getvalue()


def _english_rules(word: str) -> str:
    out: list[str] = []
    i = 0
    while i < len(word):
        for graph, ipa in _EN_DIGRAPHS:
            if word.startswith(graph, i):
                out.extend(ipa.split())
                i += len(graph)
                break
        else:
            mapped = _EN_FALLBACK.get(word[i])
            if mapped:
                out.extend(mapped.split())
            i += 1
    return " ".join(out)


__all__ = [
    "ATTRIBUTION",
    "SAMPLE_RATE",
    "TINY_AVA_MODEL",
    "VOICES",
    "VOICE_LANGUAGE",
    "TinyAvaEngine",
    "TinyAvaUnavailable",
    "normalize",
    "split_sentences",
]
