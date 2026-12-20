"""Persian (fa-IR) as a first-class spoken language: normalisation, numbers,
punctuation, streaming, language-aware voice routing, local + cloud Persian
voices, provider failure and no paid fallback, and Persian voice + Knowledge."""

from __future__ import annotations

import base64
import io
import json
import os
import wave
from typing import Any

import httpx
import pytest

from sam.tts.azure import AZURE_REGIONS, AzureSpeechProvider, speech_url, ssml
from sam.tts.credentials import FakeTTSCredentialProvider, TTSCredentialReference
from sam.tts.elevenlabs import elevenlabs_languages
from sam.tts.errors import TTSProviderError, TTSValidationError
from sam.tts.models import ProviderSynthesisRequest, TTSAudioFormat
from sam.voice.speaking_style import (
    PhraseBuffer,
    normalize_persian,
    persian_number_words,
    persian_numbers,
    prepare_for_voice,
    speech_language,
    split_by_language,
    spoken_text,
)
from sam.voice_local.neural_tts import TinyAvaEngine, normalize, split_sentences
from tests.knowledge_support import ContextAgent, make_pdf
from tests.test_knowledge_library import import_doc
from tests.test_sam_speech import enable, play
from tests.test_voice_wake import WakeBridge

FA_1 = "سلام، من سام هستم. خوشحالم که صدات رو می‌شنوم."
FA_2 = "امروز می‌تونیم روی پروژه‌ات کار کنیم و مرحله به مرحله جلو بریم."
FA_3 = "اگر سوالی داری، بپرس. من گوش می‌دم."
STREAM = "cd" * 16


def _wav(seconds: float = 0.2) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(24000)
        handle.writeframes(b"\x00\x00" * int(24000 * seconds))
    return out.getvalue()


class FakeNeural:
    """Stands in for the on-device tiny-ava engine."""

    def __init__(self, *, ready: bool = True, fail: bool = False) -> None:
        self.ready, self.fail = ready, fail
        self.calls: list[tuple[str, str, float]] = []

    def available(self) -> bool:
        return self.ready

    def synthesize(self, text: str, voice: str, speed: float = 1.0) -> bytes:
        self.calls.append((text, voice, speed))
        if self.fail:
            raise RuntimeError("engine failed")
        return _wav()


def bridge(neural: FakeNeural | None = None, **kw: Any) -> WakeBridge:
    b = WakeBridge(voice_identity_mode="development_bypass", **kw)
    b.runtime.neural_voice = neural if neural is not None else FakeNeural()
    enable(b)
    return b


# ---------------------------------------------------------- normalisation


def test_persian_unicode_is_normalised_without_changing_meaning() -> None:
    assert normalize_persian("علي كتاب") == "علی کتاب"  # Arabic ي/ك -> ی/ک
    assert normalize_persian("سلامــــ") == "سلام"  # tatweel
    assert normalize_persian("\u202bسلام\u202c\u200f") == "سلام"  # bidi controls
    assert normalize_persian("می\u200c\u200cشنوم") == "می\u200cشنوم"
    assert normalize_persian("کتاب\u200c خوب") == "کتاب خوب"  # ZWNJ beside a space
    assert normalize_persian("plain English") == "plain English"


def test_persian_numbers_are_spoken_as_persian_words() -> None:
    assert persian_number_words(1403) == "هزار و چهارصد و سه"
    assert persian_number_words(2025) == "دو هزار و بیست و پنج"
    assert persian_number_words(1_250_000) == "یک میلیون و دویست و پنجاه هزار"
    assert persian_numbers("سال ۱۴۰۳") == "سال هزار و چهارصد و سه"
    assert persian_numbers("۲۵٪ رشد") == "بیست و پنج درصد رشد"
    assert persian_numbers("٣٫٥ میلیون") == "سه ممیز پنج میلیون"  # Arabic-Indic
    assert persian_numbers("1,250 نفر") == "هزار و دویست و پنجاه نفر"
    # Only Persian phrases are converted; English keeps its digits.
    assert prepare_for_voice("Version 3 ships today.", "en") == "Version 3 ships today."


def test_persian_punctuation_survives_cleaning_and_markdown_is_removed() -> None:
    assert spoken_text("**سلام**؛ این [S1] تست است .") == "سلام؛ این تست است."
    assert spoken_text("- اول\n- دوم") == "اول. دوم"
    assert "https" not in spoken_text("ببین https://example.com/x این را")
    assert spoken_text("آیا آماده‌ای ؟") == "آیا آماده‌ای؟"


def test_persian_sentence_streaming_splits_at_persian_punctuation() -> None:
    buffer = PhraseBuffer()
    out = buffer.feed(
        "سلام، من سام هستم و خوشحالم؛ امروز روی پروژه کار می‌کنیم. "
        "آیا آماده‌ای که شروع کنیم؟ "
    )
    assert out == [
        "سلام، من سام هستم و خوشحالم؛",
        "امروز روی پروژه کار می‌کنیم.",
        "آیا آماده‌ای که شروع کنیم؟",
    ]
    assert buffer.flush() == ""


def test_language_routing_follows_the_script_and_splits_only_at_sentences() -> None:
    assert speech_language(FA_1) == "fa"
    assert speech_language("Open the React project.") == "en"
    assert speech_language("پروژه React رو باز کن.") == "fa"  # embedded name
    assert split_by_language(f"Hello there. {FA_1} Thanks!") == [
        ("en", "Hello there."),
        ("fa", FA_1),
        ("en", "Thanks!"),
    ]


# ------------------------------------------------------------- routing


def test_persian_reply_is_routed_to_the_local_persian_voice() -> None:
    neural = FakeNeural()
    b = bridge(neural)
    status = b.post("/speech/status", {"language": "fa"}).json()
    assert status["state"] == "SAM_VOICE_READY"
    assert status["voice_id"] == "tiny-ava-mana" and status["cost_class"] == "local"
    # The turn says "en", the text is Persian: the Persian voice speaks it.
    ticket = b.runtime.sam_speech.queue(FA_1, "en")
    played = play(b, ticket.speech_id)
    assert played["kind"] == "audio" and played["audio_format"] == "wav"
    assert played["language"] == "fa" and base64.b64decode(played["audio_base64"])
    assert neural.calls == [(FA_1, "mana", 1.0)]
    # English stays with Samantha (macOS) even when Persian is installed.
    english = b.runtime.sam_speech.queue("Hello, I'm Sam.", "fa")
    assert play(b, english.speech_id)["kind"] == "local"


def test_without_a_persian_voice_sam_never_hands_persian_to_samantha() -> None:
    b = bridge(FakeNeural(ready=False))
    ticket = b.runtime.sam_speech.queue(FA_1, "en")
    assert ticket.status == "denied"
    assert ticket.reason_code == "speech_language_unavailable"


def test_speed_uses_the_engines_native_control() -> None:
    neural = FakeNeural()
    b = bridge(neural)
    b.post("/speech/settings", {"enabled": True, "rate": "brisk"})
    play(b, b.runtime.sam_speech.queue(FA_2, "fa").speech_id)
    assert neural.calls[-1][2] == 1.1


def test_streamed_persian_reply_is_spoken_phrase_by_phrase() -> None:
    neural = FakeNeural()
    b = bridge(neural)
    streams = b.runtime.voice_streams
    assert streams.begin(STREAM) == STREAM
    writer = streams.writer(STREAM, "en")
    for piece in (FA_1[:20], FA_1[20:] + " ", FA_2 + " ", FA_3):
        writer(piece)
    tickets, done, _ = streams.poll(STREAM, 0)
    assert tickets and not done  # speaking starts before the reply ends
    writer.complete(None)
    tickets, done, _ = streams.poll(STREAM, 0)
    assert done and len(tickets) >= 3
    kinds = [play(b, t)["kind"] for t in tickets]
    assert set(kinds) == {"audio"}
    spoken = " ".join(call[0] for call in neural.calls)
    assert "هستم" in spoken and "جلو بریم" in spoken and "گوش می‌دم" in spoken


def test_mixed_reply_uses_each_languages_voice_at_sentence_boundaries() -> None:
    neural = FakeNeural()
    b = bridge(neural)
    streams = b.runtime.voice_streams
    streams.begin(STREAM)
    writer = streams.writer(STREAM, "fa")
    writer.complete("Here is the summary you asked for. " + FA_2)
    tickets, done, _ = streams.poll(STREAM, 0)
    kinds = [play(b, t) for t in tickets]
    assert [(k["kind"], k["language"]) for k in kinds] == [
        ("local", "en"),
        ("audio", "fa"),
    ]


# --------------------------------------------- fallback / failure / paid


def test_unconfigured_cloud_choice_falls_back_to_local_never_to_paid() -> None:
    neural = FakeNeural()
    b = bridge(neural)
    lab = b.post(
        "/speech/voices/choose", {"language": "fa", "voice_id": "azure-dilara"}
    )
    assert lab.status_code == 200
    status = b.post("/speech/status", {"language": "fa"}).json()
    assert status["chosen_voice"] == "azure-dilara"
    assert status["voice_id"] == "tiny-ava-mana" and status["external"] is False


def test_local_persian_failure_is_reported_not_silent_or_cloud() -> None:
    b = bridge(FakeNeural(fail=True))
    played = play(b, b.runtime.sam_speech.queue(FA_1, "fa").speech_id)
    assert played["status"] == "failed"
    assert played["reason_code"] == "local_voice_unavailable"


def test_local_english_neural_failure_falls_back_to_samantha() -> None:
    b = bridge(FakeNeural(fail=True))
    b.post("/speech/voices/choose", {"language": "en", "voice_id": "tiny-ava-maya"})
    played = play(b, b.runtime.sam_speech.queue("Hello there, friend.", "en").speech_id)
    assert played["kind"] == "local" and played["reason_code"] == "local_voice_fallback"


def test_elevenlabs_is_never_used_for_persian_on_models_that_cannot_speak_it() -> None:
    assert "fa" in elevenlabs_languages("eleven_v4_turbo")
    assert elevenlabs_languages("eleven_multilingual_v2") == frozenset({"en"})
    assert elevenlabs_languages("eleven_flash_v2_5") == frozenset({"en"})


# ---------------------------------------------------------------- Voice Lab


def test_voice_lab_lists_every_voice_with_honest_cost_and_state() -> None:
    b = bridge(FakeNeural())
    lab = b.post("/speech/voices", {}).json()
    rows = {(o["voice_id"], o["language"]): o for o in lab["options"]}
    assert rows[("tiny-ava-mana", "fa")]["cost"] == "local_free"
    assert rows[("tiny-ava-mana", "fa")]["state"] == "ready"
    assert rows[("tiny-ava-mana", "fa")]["in_use"] is True
    assert rows[("azure-dilara", "fa")]["cost"] == "cloud_free_tier"
    assert rows[("azure-dilara", "fa")]["state"] == "not_configured"
    assert rows[("elevenlabs", "fa")]["cost"] == "usage"
    assert rows[("macos-samantha", "en")]["location"] == "local"
    assert "tiny-ava" in lab["attribution"] and lab["region"] is None
    assert "key" not in json.dumps(lab).lower()


def test_voice_lab_preview_is_a_fixed_phrase_in_one_exact_voice() -> None:
    neural = FakeNeural()
    b = bridge(neural)
    ticket = b.post(
        "/speech/voices/preview", {"language": "fa", "voice_id": "tiny-ava-mana"}
    ).json()
    played = play(b, ticket["speech_id"])
    assert played["kind"] == "audio" and "سام" in neural.calls[-1][0]
    # An unavailable voice is refused, never silently swapped for another.
    refused = b.post(
        "/speech/voices/preview", {"language": "fa", "voice_id": "azure-farid"}
    ).json()
    assert refused["status"] == "denied"
    for bad in (
        {"language": "fa", "voice_id": "../../x"},
        {"language": "de", "voice_id": "tiny-ava-mana"},
        {"language": "fa", "voice_id": "tiny-ava-mana", "text": "say this"},
    ):
        assert b.post("/speech/voices/preview", bad).status_code == 422


def test_voice_choices_and_region_are_closed_sets() -> None:
    b = bridge(FakeNeural())
    b.post("/speech/voices/choose", {"language": "fa", "voice_id": "macos-samantha"})
    assert b.runtime.owner_settings.choice("voice.fa_voice") == "tiny-ava-mana"
    b.post("/speech/voices/region", {"region": "westeurope"})
    assert b.runtime.owner_settings.choice("voice.azure_region") == "westeurope"
    b.post("/speech/voices/region", {"region": "evilhost"})
    assert b.runtime.owner_settings.choice("voice.azure_region") == "westeurope"


# ------------------------------------------------------------- Azure (mock)


def _azure(handler: Any, region: str | None = "westeurope") -> AzureSpeechProvider:
    ref = TTSCredentialReference(provider_id="azure-speech", credential_id="a")
    creds = FakeTTSCredentialProvider()
    creds.add(ref, "AZURE-TEST-KEY-123")
    return AzureSpeechProvider(
        credentials=creds,
        credential_reference=ref,
        region=lambda: region,
        transport=httpx.MockTransport(handler),
    )


def _request(text: str = FA_1, voice: str = "fa-IR-DilaraNeural", speed: float = 1.0):
    return ProviderSynthesisRequest(
        synthesis_id="s1",
        text=text,
        voice_reference=voice,
        model="azure-neural",
        output_format=TTSAudioFormat.MP3,
        speed=speed,
    )


def test_azure_request_is_exact_and_the_key_is_only_in_its_header() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200, headers={"content-type": "audio/mpeg"}, content=b"ID3" + b"\0" * 64
        )

    provider = _azure(handler)
    result = provider.synthesize(_request(speed=1.1), timeout_seconds=10)
    assert result.audio_bytes.startswith(b"ID3")
    (request,) = seen
    assert str(request.url) == (
        "https://westeurope.tts.speech.microsoft.com/cognitiveservices/v1"
    )
    assert request.headers["ocp-apim-subscription-key"] == "AZURE-TEST-KEY-123"
    assert request.headers["content-type"] == "application/ssml+xml"
    assert request.headers["x-microsoft-outputformat"].endswith("mono-mp3")
    body = request.content.decode()
    assert "fa-IR-DilaraNeural" in body and "rate='+10%'" in body and FA_1 in body
    assert "AZURE-TEST-KEY" not in body and "AZURE-TEST-KEY" not in repr(provider)


def test_azure_ssml_escapes_text_and_refuses_unknown_voices_and_regions() -> None:
    markup = ssml("<voice name='x'>&", "fa-IR-FaridNeural", 1.0)
    assert "&lt;voice name=&apos;x&apos;&gt;&amp;" in markup
    with pytest.raises(TTSValidationError):
        ssml("x", "en-US-JennyNeural", 1.0)
    with pytest.raises(TTSValidationError):
        speech_url("evil.example.com#")
    assert all(speech_url(r).startswith(f"https://{r}.tts.") for r in AZURE_REGIONS)


def test_azure_errors_are_generic_and_never_echo_the_body() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, content=b"secret server detail AZURE-TEST-KEY-123")

    with pytest.raises(TTSProviderError) as caught:
        _azure(handler).synthesize(_request(), timeout_seconds=10)
    assert "secret" not in str(caught.value) and "AZURE" not in str(caught.value)


def test_azure_without_region_fails_closed_before_any_request() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("no request may be sent")

    with pytest.raises(Exception) as caught:
        _azure(handler, region=None).synthesize(_request(), timeout_seconds=10)
    assert "region" in str(caught.value)


# ---------------------------------------------- local engine front end


def test_tiny_ava_front_end_normalises_and_splits_persian() -> None:
    assert normalize("كتاب، خوب؟") == "کتاب, خوب?"
    assert split_sentences(f"{FA_1} {FA_3}") == [
        "سلام، من سام هستم.",
        "خوشحالم که صدات رو می‌شنوم.",
        "اگر سوالی داری، بپرس.",
        "من گوش می‌دم.",
    ]


def test_tiny_ava_refuses_unoffered_voices_and_unbounded_input(tmp_path: Any) -> None:
    engine = TinyAvaEngine(root=tmp_path)
    assert engine.available() is False  # nothing installed: never downloads
    with pytest.raises(ValueError):
        engine.synthesize("سلام", "parisa")  # data licence unstated: not offered
    with pytest.raises(ValueError):
        engine.synthesize("x" * 3000, "mana")


@pytest.mark.skipif(
    os.environ.get("SAM_RUN_LOCAL_VOICE") != "1",
    reason="set SAM_RUN_LOCAL_VOICE=1 with the verified tiny-ava model installed",
)
def test_real_tiny_ava_speaks_the_three_persian_test_phrases() -> None:
    engine = TinyAvaEngine()
    assert engine.available()
    for phrase in (FA_1, FA_2, FA_3):
        audio = engine.synthesize(phrase, "mana")
        with wave.open(io.BytesIO(audio)) as handle:
            assert handle.getframerate() == 24000
            assert handle.getnframes() / 24000 > 1.5  # real speech, not dots


# --------------------------------------------- Persian voice + Knowledge


def test_persian_voice_question_about_a_document_is_grounded_and_spoken() -> None:
    agent = ContextAgent(
        reply="طبق سندی که اضافه کردی، پروتکل زوربلاکس به هفت دست‌دهی نیاز دارد. [S1]"
    )
    neural = FakeNeural()
    b = bridge(
        neural, agent=agent, text="در مورد فایلی که آپلود کردم توضیح بده: Zorblax"
    )
    pages = [
        "Station manual.",
        "Weather logging.",
        "The Zorblax protocol requires exactly seven handshakes.",
    ]
    import_doc(b, make_pdf(pages))
    body = b.post(
        "/voice/utterance",
        {"audio_base64": b.clip(), "hands_free": True, "stream_id": STREAM},
    ).json()
    assert body["status"] == "ok", body
    assert any("seven handshakes" in part for part in agent.contexts[-1])
    assert [c["page"] for c in body["citations"]] == [3]  # History only
    tickets = b.post("/voice/stream", {"stream_id": STREAM, "after": 0}).json()
    played = [play(b, t) for t in tickets["speech_ids"]]
    assert played and all(
        p["kind"] == "audio" and p["language"] == "fa" for p in played
    )
    spoken = " ".join(call[0] for call in neural.calls)
    assert "هفت" in spoken and "[S" not in spoken
