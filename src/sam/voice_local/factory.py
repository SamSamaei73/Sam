"""Compose the real local voice stack from trusted settings, or report that it
is not available. Never raises for a missing optional dependency or model: an
unavailable stack simply leaves voice identity 'not configured'."""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

from sam.core.config import Settings
from sam.voice.transcription import TranscriptionProvider
from sam.voice_identity.providers import SpeakerEmbeddingProvider
from sam.voice_identity.store import MacOSKeychainVoiceProfileStore, VoiceProfileStore
from sam.voice_local.registry import (
    default_model_root,
    model_dir,
    speaker_model,
    stt_model,
    verify_model,
)
from sam.voice_local.speaker import SpeechBrainEcapaEmbeddingProvider
from sam.voice_local.speaker_wespeaker import WeSpeakerEmbeddingProvider
from sam.voice_local.stt import (
    WAKE_THREADS,
    LocalWhisperTranscriptionProvider,
    conversation_threads,
)


@dataclass(frozen=True)
class LocalVoiceStack:
    embedder: SpeakerEmbeddingProvider
    store: VoiceProfileStore
    transcriber: TranscriptionProvider
    # Fast local recognizer used ONLY to check a short clip for "Sam".
    wake_transcriber: TranscriptionProvider


def local_voice_readiness(settings: Settings, model_root: Path | None = None) -> str:
    """Why the local voice stack is or is not available, for the owner's
    setup screen: ``disabled`` | ``models_missing`` | ``keychain_unavailable``
    | ``ready``. Looks only at the pinned model files and whether the Keychain
    backend can be opened; never at a profile, template or secret."""

    if not settings.voice_identity_enabled or sys.platform != "darwin":
        return "disabled"
    root = model_root or default_model_root()
    speaker = speaker_model(settings.local_speaker_model)
    stt = stt_model(settings.local_stt_model)
    wake = stt_model(settings.local_wake_model)
    if not (
        verify_model(model_dir(root, speaker), speaker)
        and verify_model(model_dir(root, stt), stt)
        and verify_model(model_dir(root, wake), wake)
    ):
        return "models_missing"
    try:
        MacOSKeychainVoiceProfileStore()
    except Exception:
        return "keychain_unavailable"
    return "ready"


def local_voice_from_settings(
    settings: Settings, model_root: Path | None = None
) -> LocalVoiceStack | None:
    if not settings.voice_identity_enabled or sys.platform != "darwin":
        return None
    root = model_root or default_model_root()
    speaker = speaker_model(settings.local_speaker_model)
    stt = stt_model(settings.local_stt_model)
    wake = stt_model(settings.local_wake_model)
    if not (
        verify_model(model_dir(root, speaker), speaker)
        and verify_model(model_dir(root, stt), stt)
        and verify_model(model_dir(root, wake), wake)
    ):
        return None  # models are acquired explicitly (sam.voice_local.setup)
    try:
        store = MacOSKeychainVoiceProfileStore()  # no insecure fallback
    except Exception:
        return None
    return LocalVoiceStack(
        embedder=(
            WeSpeakerEmbeddingProvider(root)
            if settings.local_speaker_model == "wespeaker"
            else SpeechBrainEcapaEmbeddingProvider(root)
        ),
        store=store,
        transcriber=LocalWhisperTranscriptionProvider(
            settings.local_stt_model, root, cpu_threads=conversation_threads()
        ),
        wake_transcriber=LocalWhisperTranscriptionProvider(
            settings.local_wake_model, root, cpu_threads=WAKE_THREADS
        ),
    )


__all__ = ["LocalVoiceStack", "local_voice_from_settings", "local_voice_readiness"]
