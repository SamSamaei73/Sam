"""Premium natural voice (ElevenLabs): owner choice + Keychain key + external
consent; local Samantha stays the default and the automatic backup. The vendor
is never an authority: PermissionEngine and Sam's speech gate decide.

Fake/MockTransport only: no network, no real key, no billing."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from sam.core.config import Settings
from sam.desktop.runtime import PREMIUM_SPEECH_PROFILE, elevenlabs_speech_from_settings
from sam.desktop.speech import SamSpeechService
from sam.system.secrets import KNOWN_SECRETS
from sam.tts import elevenlabs
from sam.tts.credentials import FakeTTSCredentialProvider, TTSCredentialReference
from sam.tts.errors import (
    TTSAuthenticationError,
    TTSInvalidAudioError,
    TTSProviderError,
    TTSValidationError,
)
from sam.tts.models import ProviderSynthesisRequest, TTSAudioFormat
from sam.tts.provider import FakeSpeechSynthesisProvider
from tests.desktop_support import Bridge

KEY = "el-test-key-not-real-0123456789"
VOICE = "OZ0L6eISlOejga3XjDFt"
MP3 = b"\xff\xfb\x90\x00" + b"\x00" * 400


@pytest.fixture(autouse=True)
def local_catalog(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        SamSpeechService,
        "local_voice",
        lambda self, lang: "Samantha" if lang == "en" else None,
    )


def premium_bridge(provider: FakeSpeechSynthesisProvider | None = None) -> Bridge:
    return Bridge(
        tts=provider or FakeSpeechSynthesisProvider(provider_id="elevenlabs"),
        speech_profile_id=PREMIUM_SPEECH_PROFILE,
    )


def settings(b: Bridge, **body: Any) -> dict[str, Any]:
    return dict(b.post("/speech/settings", {"enabled": True, **body}).json())


def preview_and_play(b: Bridge) -> dict[str, Any]:
    ticket = b.post("/speech/preview", {}).json()["speech_id"]
    assert ticket
    return dict(b.post("/speech/play", {"speech_id": ticket}).json())


# --------------------------------------------------------- owner selection


def test_local_voice_stays_the_default_even_when_premium_is_configured() -> None:
    provider = FakeSpeechSynthesisProvider(provider_id="elevenlabs")
    b = premium_bridge(provider)
    status = settings(b)
    assert status["provider"] == "macos-system" and status["external"] is False
    assert status["voice_choice"] == "local" and status["premium_available"] is True
    assert status["cost_class"] == "local"
    assert preview_and_play(b)["kind"] == "local"
    assert provider.call_count == 0  # no paid call without the owner's choice


def test_premium_needs_the_owners_choice_and_separate_external_consent() -> None:
    provider = FakeSpeechSynthesisProvider(provider_id="elevenlabs")
    b = premium_bridge(provider)
    status = settings(b, provider="premium")
    assert status["provider"] == "elevenlabs" and status["cost_class"] == "usage"
    assert status["reason_code"] == "external_speech_consent_required"
    assert b.post("/speech/preview", {}).json()["speech_id"] is None
    status = settings(b, external_approved=True, provider="premium")
    assert status["state"] == "SAM_VOICE_READY"
    played = preview_and_play(b)
    assert played["kind"] == "audio" and played["audio_base64"]
    assert provider.call_count == 1
    assert provider.seen_voices == ["abcdef0123456789abcdef0123456789"]


def test_a_failed_premium_voice_is_spoken_by_the_local_voice_instead() -> None:
    provider = FakeSpeechSynthesisProvider(
        provider_id="elevenlabs", raises=RuntimeError("network down")
    )
    b = premium_bridge(provider)
    settings(b, external_approved=True, provider="premium")
    played = preview_and_play(b)
    assert played["status"] == "ok" and played["kind"] == "local"
    assert played["reason_code"] == "local_voice_fallback"
    assert provider.call_count == 1  # one attempt, no retry, no other vendor


def test_premium_choice_without_a_configured_vendor_uses_the_local_voice() -> None:
    b = Bridge()  # no external speech configured at all
    status = settings(b, provider="premium")
    assert status["voice_choice"] == "premium" and status["premium_available"] is False
    assert status["provider"] == "macos-system" and status["state"] == "SAM_VOICE_READY"


@pytest.mark.parametrize(
    "body",
    [
        {"provider": "elevenlabs"},
        {"provider": "premium", "voice_id": VOICE},
        {"rate": "-r 900"},
        {"provider": "premium", "api_key": KEY},
    ],
)
def test_the_webview_can_only_send_closed_choices(body: dict[str, Any]) -> None:
    b = premium_bridge()
    assert b.post("/speech/settings", {"enabled": True, **body}).status_code == 422


def test_speaking_speed_reaches_local_playback_as_a_number() -> None:
    b = Bridge()
    status = settings(b, rate="brisk")
    assert status["rate"] == "brisk"
    assert preview_and_play(b)["rate"] == 200
    settings(b, rate="relaxed")
    assert preview_and_play(b)["rate"] == 165


# ------------------------------------------------------------ composition


def test_premium_is_composed_only_with_a_keychain_key() -> None:
    assert "elevenlabs_api_key" in KNOWN_SECRETS
    assert elevenlabs_speech_from_settings(Settings()) is None
    built = elevenlabs_speech_from_settings(Settings(elevenlabs_api_key=SecretStr(KEY)))
    assert built is not None
    provider, profile = built
    assert provider.provider_id == "elevenlabs"
    assert profile.profile_id == PREMIUM_SPEECH_PROFILE
    assert profile.provider_voice_reference == elevenlabs.ELEVENLABS_DEFAULT_VOICE
    assert KEY not in repr(provider) and KEY not in repr(profile)
    bad = Settings(elevenlabs_api_key=SecretStr(KEY), elevenlabs_model="expensive_v9")
    assert elevenlabs_speech_from_settings(bad) is None


# --------------------------------------------------- the provider adapter


def _provider(handler: Any) -> elevenlabs.ElevenLabsProvider:
    ref = TTSCredentialReference(provider_id="elevenlabs", credential_id="el")
    creds = FakeTTSCredentialProvider()
    creds.add(ref, KEY)
    return elevenlabs.ElevenLabsProvider(
        credentials=creds,
        credential_reference=ref,
        transport=httpx.MockTransport(handler),
    )


def _req(**over: Any) -> ProviderSynthesisRequest:
    fields: dict[str, Any] = dict(
        synthesis_id="syn-1",
        text="Hi, I'm listening.",
        voice_reference=VOICE,
        model="eleven_v4_turbo",
        output_format=TTSAudioFormat.MP3,
    )
    fields.update(over)
    return ProviderSynthesisRequest(**fields)


def test_exact_pinned_request_with_the_key_only_in_its_header() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, content=MP3, headers={"content-type": "audio/mpeg"})

    result = _provider(handler).synthesize(_req(), timeout_seconds=10)
    assert result.audio_bytes == MP3
    (request,) = seen
    assert request.method == "POST"
    assert str(request.url) == (
        f"https://api.elevenlabs.io/v1/text-to-speech/{VOICE}?output_format=mp3_44100_128"
    )
    assert request.headers["xi-api-key"] == KEY
    assert json.loads(request.content) == {
        "text": "Hi, I'm listening.",
        "model_id": "eleven_v4_turbo",
    }
    assert KEY not in str(request.url) and KEY not in request.content.decode()


@pytest.mark.parametrize(
    ("over", "error"),
    [
        ({"voice_reference": "../../v1/user"}, TTSValidationError),
        ({"voice_reference": "x" * 21}, TTSValidationError),
        ({"model": "eleven_unknown"}, TTSValidationError),
    ],
)
def test_bad_trusted_values_fail_before_any_request(
    over: dict[str, Any], error: type[Exception]
) -> None:
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(200, content=MP3)

    with pytest.raises(error):
        _provider(handler).synthesize(_req(**over), timeout_seconds=10)
    assert calls == []


@pytest.mark.parametrize(
    ("response", "error"),
    [
        (
            httpx.Response(302, headers={"location": "https://evil.example/"}),
            TTSProviderError,
        ),
        (httpx.Response(401, json={"detail": KEY}), TTSAuthenticationError),
        (httpx.Response(500, text="internal"), TTSProviderError),
        (httpx.Response(200, json={"error": "nope"}), TTSInvalidAudioError),
    ],
)
def test_errors_are_generic_and_never_echo_the_body(
    response: httpx.Response, error: type[Exception]
) -> None:
    with pytest.raises(error) as caught:
        _provider(lambda request: response).synthesize(_req(), timeout_seconds=10)
    assert KEY not in str(caught.value)
