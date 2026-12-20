"""Azure AI Speech text-to-speech: Sam's optional CLOUD voices for Persian
(fa-IR Dilara / Farid) and English (Ava), usable on Azure's free F0 tier.

Official REST API (researched 2026-12-20; see docs/persian-voice.md):
``POST https://{region}.tts.speech.microsoft.com/cognitiveservices/v1`` with
``Ocp-Apim-Subscription-Key``, ``Content-Type: application/ssml+xml``,
``X-Microsoft-OutputFormat`` and a ``User-Agent``; the body is SSML. Microsoft
states real-time synthesis input text and output audio are not stored.

Azure is a voice VENDOR, never an authority: it receives only text Sam's
gateway has already authorized (PermissionEngine SPEECH_SYNTHESIS SEND, owner
consent for external speech, no PRIVATE content). Hardening:

* **Fixed host shape** — the region is one of ``AZURE_REGIONS`` (an owner
  choice from a closed list, never free text), so the only reachable hosts are
  ``<listed region>.tts.speech.microsoft.com`` over HTTPS.
* **Fixed voices** — ``AZURE_VOICES`` only; the SSML is built here with every
  text character XML-escaped, so text can never become markup.
* **No redirects, no ambient config**, finite timeouts, bounded body, one
  request, no retry, no error-body leakage. The key exists only in the header.
* **Free tier stays free**: F0 has no pay-as-you-go meter; Sam never creates
  or upgrades an Azure resource.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from urllib.parse import urlsplit, urlunsplit
from xml.sax.saxutils import escape

import httpx

from sam.tts.credentials import TTSCredentialProvider, TTSCredentialReference
from sam.tts.elevenlabs import _read, build_client
from sam.tts.errors import (
    TTSCredentialError,
    TTSError,
    TTSProviderError,
    TTSTimeoutError,
    TTSValidationError,
)
from sam.tts.models import (
    MAX_TTS_TIMEOUT_SECONDS,
    ProviderSynthesisRequest,
    ProviderSynthesisResult,
    TTSAudioFormat,
)

AZURE_PROVIDER_ID = "azure-speech"
AZURE_MODEL = "azure-neural"
AZURE_OUTPUT = "audio-24khz-48kbitrate-mono-mp3"
AZURE_HOST_SUFFIX = ".tts.speech.microsoft.com"
# Closed list of Speech regions the owner can pick (Settings → Voice Lab).
AZURE_REGIONS: tuple[str, ...] = (
    "eastus",
    "eastus2",
    "westus",
    "westus2",
    "westeurope",
    "northeurope",
    "uksouth",
    "francecentral",
    "germanywestcentral",
    "swedencentral",
    "uaenorth",
    "centralindia",
    "southeastasia",
    "japaneast",
    "australiaeast",
    "canadacentral",
)
# voice name -> SSML xml:lang. Nothing else can be requested.
AZURE_VOICES: dict[str, str] = {
    "fa-IR-DilaraNeural": "fa-IR",
    "fa-IR-FaridNeural": "fa-IR",
    "en-US-AvaNeural": "en-US",
}


def speech_url(region: str) -> str:
    if region not in AZURE_REGIONS:
        raise TTSValidationError("speech region is not allowed")
    # Built from parts: the host is ``<listed region>`` + the fixed suffix.
    url = urlunsplit(
        ("https", f"{region}{AZURE_HOST_SUFFIX}", "/cognitiveservices/v1", "", "")
    )
    parts = urlsplit(url)
    if (
        parts.scheme != "https"
        or parts.hostname != f"{region}{AZURE_HOST_SUFFIX}"
        or parts.port not in (None, 443)
        or parts.username is not None
        or parts.password is not None
    ):
        raise TTSProviderError("endpoint is not the trusted Azure endpoint")
    return url


def ssml(text: str, voice: str, speed: float) -> str:
    language = AZURE_VOICES.get(voice)
    if language is None:
        raise TTSValidationError("voice is not allowed")
    if not 0.7 <= speed <= 1.2:
        raise TTSValidationError("speed is out of bounds")
    percent = round((speed - 1.0) * 100)
    rate = f"{percent:+d}%"
    body = escape(text, {'"': "&quot;", "'": "&apos;"})
    return (
        f"<speak version='1.0' xml:lang='{language}'>"
        f"<voice name='{voice}'><prosody rate='{rate}'>{body}</prosody></voice>"
        "</speak>"
    )


class AzureSpeechProvider:
    """``SpeechSynthesisProvider`` backed by Azure AI Speech REST TTS."""

    provider_id = AZURE_PROVIDER_ID

    def __init__(
        self,
        *,
        credentials: TTSCredentialProvider,
        credential_reference: TTSCredentialReference,
        region: Callable[[], str | None],
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if credential_reference.provider_id != AZURE_PROVIDER_ID:
            raise ValueError("credential reference is not for this provider")
        self._credentials = credentials
        self._reference = credential_reference
        self._region = region
        self._transport = transport

    def synthesize(
        self, request: ProviderSynthesisRequest, *, timeout_seconds: float
    ) -> ProviderSynthesisResult:
        if not 0 < timeout_seconds <= MAX_TTS_TIMEOUT_SECONDS:
            raise TTSValidationError("timeout is out of bounds")
        if request.model != AZURE_MODEL:
            raise TTSValidationError("voice model is not allowed")
        if request.output_format is not TTSAudioFormat.MP3:
            raise TTSValidationError("output format is not supported")
        region = self._region()
        if region is None:
            raise TTSCredentialError("speech region is not configured")
        url = speech_url(region)
        body = ssml(request.text, request.voice_reference, request.speed)
        try:
            credential = self._credentials.resolve(self._reference)
        except TTSError:
            raise
        except Exception:
            raise TTSCredentialError("credential is not available") from None
        headers = {
            "Ocp-Apim-Subscription-Key": credential.reveal(),
            "Content-Type": "application/ssml+xml",
            "X-Microsoft-OutputFormat": AZURE_OUTPUT,
            "Accept-Encoding": "identity",
            "User-Agent": "sam-tts",
        }
        deadline = time.monotonic() + timeout_seconds
        try:
            with build_client(self._transport, timeout_seconds) as client:
                with client.stream(
                    "POST", url, headers=headers, content=body.encode("utf-8")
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
        return f"AzureSpeechProvider(provider_id={self.provider_id!r})"


__all__ = [
    "AZURE_MODEL",
    "AZURE_PROVIDER_ID",
    "AZURE_REGIONS",
    "AZURE_VOICES",
    "AzureSpeechProvider",
    "speech_url",
    "ssml",
]
