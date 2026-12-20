"""Fixed owner-only speech controls. No caller-provided speech text or authority."""

from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from sam.desktop.runtime import DesktopRuntime
from sam.desktop.security import owner_bridge_runtime
from sam.desktop.speech import (
    LAB_PREVIEW,
    PREVIEW,
    SamVoiceStatus,
    SpeechPlaybackResponse,
    SpeechTicketResponse,
    VoiceLabResponse,
)
from sam.language.catalog import LanguageCode

router = APIRouter(prefix="/desktop/v1/speech", tags=["sam-speech"])
_owner = Depends(owner_bridge_runtime)


class SpeechLanguage(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    language: LanguageCode = "en"


class SpeechSettings(SpeechLanguage):
    enabled: StrictBool
    external_approved: StrictBool = False
    # Owner choices (closed sets). Choosing "premium" never enables it by
    # itself: a Keychain key AND external-speech consent are still required.
    provider: Literal["local", "premium"] | None = None
    rate: Literal["relaxed", "normal", "brisk"] | None = None


class SpeechPlayback(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    speech_id: str = Field(pattern=r"^[a-f0-9]{32}$")


@router.post("/status", response_model=SamVoiceStatus)
def speech_status(
    payload: SpeechLanguage, runtime: DesktopRuntime = _owner
) -> SamVoiceStatus:
    return runtime.sam_speech.status(payload.language)


@router.post("/settings", response_model=SamVoiceStatus)
def speech_settings(
    payload: SpeechSettings, runtime: DesktopRuntime = _owner
) -> SamVoiceStatus:
    runtime.sam_speech.configure(
        payload.enabled,
        payload.external_approved,
        provider=payload.provider,
        rate=payload.rate,
    )
    return runtime.sam_speech.status(payload.language)


@router.post("/preview", response_model=SpeechTicketResponse)
def speech_preview(
    payload: SpeechLanguage, runtime: DesktopRuntime = _owner
) -> SpeechTicketResponse:
    text = PREVIEW.get(payload.language)
    if text is None:
        return SpeechTicketResponse(
            status="rejected", reason_code="preview_language_unavailable"
        )
    return runtime.sam_speech.queue(text, payload.language)


_VOICE_ID = r"^[a-z0-9-]{3,40}$"


class VoiceChoice(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    language: Literal["en", "fa"]
    voice_id: str = Field(pattern=_VOICE_ID)


class VoiceRegion(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    region: str = Field(pattern=r"^[a-z0-9]{2,30}$")


@router.post("/voices", response_model=VoiceLabResponse)
def voice_lab(runtime: DesktopRuntime = _owner) -> VoiceLabResponse:
    return runtime.sam_speech.voice_lab()


@router.post("/voices/choose", response_model=VoiceLabResponse)
def voice_choose(
    payload: VoiceChoice, runtime: DesktopRuntime = _owner
) -> VoiceLabResponse:
    runtime.sam_speech.choose_voice(payload.language, payload.voice_id)
    return runtime.sam_speech.voice_lab()


@router.post("/voices/region", response_model=VoiceLabResponse)
def voice_region(
    payload: VoiceRegion, runtime: DesktopRuntime = _owner
) -> VoiceLabResponse:
    runtime.sam_speech.set_region(payload.region)
    return runtime.sam_speech.voice_lab()


@router.post("/voices/install", response_model=VoiceLabResponse)
def voice_install(runtime: DesktopRuntime = _owner) -> VoiceLabResponse:
    runtime.sam_speech.install_neural()
    return runtime.sam_speech.voice_lab()


@router.post("/voices/preview", response_model=SpeechTicketResponse)
def voice_preview(
    payload: VoiceChoice, runtime: DesktopRuntime = _owner
) -> SpeechTicketResponse:
    """The SAME fixed phrase in one exact voice (fair comparison); the text
    is a constant, never caller-provided."""

    return runtime.sam_speech.queue(
        LAB_PREVIEW[payload.language], payload.language, voice_id=payload.voice_id
    )


@router.post("/play", response_model=SpeechPlaybackResponse)
def speech_play(
    payload: SpeechPlayback, runtime: DesktopRuntime = _owner
) -> SpeechPlaybackResponse:
    return runtime.sam_speech.play(payload.speech_id)
