"""ElevenLabs text-to-speech: Sam's optional PREMIUM voice (non-streaming REST).

Official API (researched 2026-12-19; see docs/natural-voice.md):
``POST https://api.elevenlabs.io/v1/text-to-speech/{voice_id}?output_format=mp3_44100_128``
with an ``xi-api-key`` header and a JSON body ``{"text", "model_id"}``.

ElevenLabs is a voice VENDOR, never an authority: it receives only text that
Sam's gateway has already authorized (PermissionEngine SPEECH_SYNTHESIS SEND,
owner consent for external speech, no PRIVATE content). Same hardening as the
Fish provider:

* **Pinned endpoint** — module constant; host must be exactly
  ``api.elevenlabs.io`` over HTTPS; no base URL parameter, no environment.
* **No redirects, no ambient config** (``follow_redirects=False``,
  ``trust_env=False``).
* **The key exists only here**, resolved inside ``synthesize`` and sent only in
  the ``xi-api-key`` header.
* **Finite timeouts + overall deadline**, **bounded body**, identity encoding.
* **One request, no retry**, no cloning, voice-library, upload or ASR call.
* **No error-body leakage**; errors map to generic typed errors.
"""

from __future__ import annotations

import json
import re
import time
from urllib.parse import urlsplit

import httpx

from sam.tts.credentials import TTSCredentialProvider, TTSCredentialReference
from sam.tts.errors import (
    TTSAuthenticationError,
    TTSCredentialError,
    TTSError,
    TTSInvalidAudioError,
    TTSOutputTooLargeError,
    TTSProviderError,
    TTSRateLimitError,
    TTSTimeoutError,
    TTSValidationError,
)
from sam.tts.models import (
    MAX_TTS_AUDIO_BYTES,
    MAX_TTS_TIMEOUT_SECONDS,
    ProviderSynthesisRequest,
    ProviderSynthesisResult,
    TTSAudioFormat,
)

ELEVENLABS_PROVIDER_ID = "elevenlabs"
ELEVENLABS_HOST = "api.elevenlabs.io"
ELEVENLABS_TTS_BASE = "https://api.elevenlabs.io/v1/text-to-speech/"
ELEVENLABS_OUTPUT = "mp3_44100_128"
# A fixed allowlist: a typo must never silently select a different (or more
# expensive) model.
ELEVENLABS_ALLOWED_MODELS: frozenset[str] = frozenset(
    {
        "eleven_v4_turbo",
        "eleven_v4",
        "eleven_v3",
        "eleven_flash_v2_5",
        "eleven_multilingual_v2",
    }
)
# Persian (fa) is supported ONLY by these models (official models page,
# checked 2026-12-20); multilingual_v2 / flash_v2_5 would mispronounce it.
ELEVENLABS_PERSIAN_MODELS: frozenset[str] = frozenset(
    {"eleven_v4_turbo", "eleven_v4", "eleven_v3"}
)
ELEVENLABS_DEFAULT_MODEL = "eleven_v4_turbo"
# Default premium voice: a current ElevenLabs default ("Infinity") voice.
ELEVENLABS_DEFAULT_VOICE = "OZ0L6eISlOejga3XjDFt"
ELEVENLABS_LANGUAGES: frozenset[str] = frozenset({"en", "fa"})


def elevenlabs_languages(model: str) -> frozenset[str]:
    """Languages Sam may route to ``model`` (never Persian on a model that
    cannot speak it)."""

    return (
        ELEVENLABS_LANGUAGES
        if model in ELEVENLABS_PERSIAN_MODELS
        else frozenset({"en"})
    )


_VOICE_RE = re.compile(r"^[A-Za-z0-9]{20}$")


def build_client(
    transport: httpx.BaseTransport | None, timeout_seconds: float
) -> httpx.Client:
    """The one place an HTTP client is configured. Exposed for tests."""

    return httpx.Client(
        transport=transport,
        timeout=httpx.Timeout(timeout_seconds),
        follow_redirects=False,
        trust_env=False,
        http2=False,
    )


def speech_url(voice_id: str) -> str:
    if not _VOICE_RE.match(voice_id):
        raise TTSValidationError("voice reference is malformed")
    url = f"{ELEVENLABS_TTS_BASE}{voice_id}?output_format={ELEVENLABS_OUTPUT}"
    parts = urlsplit(url)
    if (
        parts.scheme != "https"
        or parts.hostname != ELEVENLABS_HOST
        or parts.port not in (None, 443)
        or parts.username is not None
        or parts.password is not None
    ):
        raise TTSProviderError("endpoint is not the trusted ElevenLabs endpoint")
    return url


def is_voice_id(value: str) -> bool:
    return bool(_VOICE_RE.match(value))


class ElevenLabsProvider:
    """``SpeechSynthesisProvider`` backed by ElevenLabs' REST TTS API."""

    provider_id = ELEVENLABS_PROVIDER_ID

    def __init__(
        self,
        *,
        credentials: TTSCredentialProvider,
        credential_reference: TTSCredentialReference,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if credential_reference.provider_id != ELEVENLABS_PROVIDER_ID:
            raise ValueError("credential reference is not for this provider")
        self._credentials = credentials
        self._reference = credential_reference
        self._transport = transport

    def synthesize(
        self, request: ProviderSynthesisRequest, *, timeout_seconds: float
    ) -> ProviderSynthesisResult:
        if not 0 < timeout_seconds <= MAX_TTS_TIMEOUT_SECONDS:
            raise TTSValidationError("timeout is out of bounds")
        if request.model not in ELEVENLABS_ALLOWED_MODELS:
            raise TTSValidationError("voice model is not allowed")
        if request.output_format is not TTSAudioFormat.MP3:
            raise TTSValidationError("output format is not supported")
        url = speech_url(request.voice_reference)
        try:
            credential = self._credentials.resolve(self._reference)
        except TTSError:
            raise
        except Exception:
            raise TTSCredentialError("credential is not available") from None
        payload: dict[str, object] = {"text": request.text, "model_id": request.model}
        if request.speed != 1.0:
            # Native speed control (documented range 0.7–1.2).
            payload["voice_settings"] = {"speed": round(request.speed, 2)}
        body = json.dumps(payload)
        headers = {
            "xi-api-key": credential.reveal(),
            "Content-Type": "application/json",
            "Accept": "audio/mpeg",
            "Accept-Encoding": "identity",
            "User-Agent": "sam-tts/0.1",
        }
        deadline = time.monotonic() + timeout_seconds
        try:
            with build_client(self._transport, timeout_seconds) as client:
                with client.stream(
                    "POST", url, headers=headers, content=body
                ) as response:
                    audio = _read(response, deadline)
                    content_type = response.headers.get("content-type")
        except TTSError:
            raise
        except httpx.TimeoutException:
            raise TTSTimeoutError("speech synthesis timed out") from None
        except Exception:
            raise TTSProviderError("speech synthesis request failed") from None
        return ProviderSynthesisResult(
            audio_bytes=audio,
            content_type=content_type[:100] if content_type else None,
        )

    def __repr__(self) -> str:
        return f"ElevenLabsProvider(provider_id={self.provider_id!r})"


def _read(response: httpx.Response, deadline: float) -> bytes:
    status = response.status_code
    if 300 <= status < 400:
        raise TTSProviderError("provider redirect was refused")
    if status in (401, 403):
        raise TTSAuthenticationError("speech synthesis was not authorized")
    if status == 429:
        raise TTSRateLimitError("speech synthesis is rate limited")
    if status != 200:
        raise TTSProviderError("speech synthesis failed")  # body never read
    if response.headers.get("content-encoding", "identity").lower() != "identity":
        raise TTSInvalidAudioError("provider used an unexpected content encoding")
    content_type = (response.headers.get("content-type") or "").lower()
    if content_type.startswith(("application/json", "text/")):
        raise TTSInvalidAudioError("provider returned a text body, not audio")
    declared = response.headers.get("content-length")
    if declared is not None:
        try:
            too_big = int(declared) > MAX_TTS_AUDIO_BYTES
        except ValueError:
            raise TTSInvalidAudioError("provider length header is malformed") from None
        if too_big:
            raise TTSOutputTooLargeError("generated audio exceeds the size limit")
    chunks: list[bytes] = []
    total = 0
    for chunk in response.iter_bytes():
        total += len(chunk)
        if total > MAX_TTS_AUDIO_BYTES:
            raise TTSOutputTooLargeError("generated audio exceeds the size limit")
        chunks.append(chunk)
        if time.monotonic() > deadline:
            raise TTSTimeoutError("speech synthesis timed out")
    if total == 0:
        raise TTSInvalidAudioError("provider returned no audio")
    return b"".join(chunks)


__all__ = [
    "ELEVENLABS_ALLOWED_MODELS",
    "ELEVENLABS_DEFAULT_MODEL",
    "ELEVENLABS_DEFAULT_VOICE",
    "ELEVENLABS_HOST",
    "ELEVENLABS_LANGUAGES",
    "ELEVENLABS_PERSIAN_MODELS",
    "ELEVENLABS_PROVIDER_ID",
    "ElevenLabsProvider",
    "build_client",
    "elevenlabs_languages",
    "is_voice_id",
    "speech_url",
]
