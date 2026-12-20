"""Development Voice Test Mode: a bounded, VISIBLE owner-voice identity bypass.

Purpose: let the basic voice product (wake -> listen -> STT -> model -> speech)
be exercised on a development build without owner speaker enrollment or
biometric matching. It is NOT production security and must be removed or
re-reviewed before any release (see docs/voice_identity.md).

Trust boundary
--------------
* The mode comes ONLY from trusted startup configuration
  (``VOICE_IDENTITY_MODE=development_bypass``). For the packaged app the Tauri
  shell sets it only when it was COMPILED with
  ``SAM_DEV_VOICE_IDENTITY_BYPASS=1``; an ordinary build can never pass it.
  No route, model response, prompt, tool output, web content or guest can
  change it at runtime.
* What it bypasses: the speaker-identity decision for an ordinary owner voice
  turn and for the wake phrase. NOTHING else.
* What it never bypasses: the PermissionEngine (every voice turn still goes
  through the voice gateway's permission checks and the agent has no tools),
  confirmations (an unverified voice can never satisfy one: confirmation ids
  are dropped), Guest Mode (when a guest session is active the normal speaker
  decision runs and the guest stays restricted), step-up/owner proofs, Career
  SEND/SUBMIT, DELETE, credentials, external speech consent.
* Convenience defaults: voice activation and "Sam speaks responses" default ON
  for the running session. They are never written to the durable owner
  settings, so leaving the mode restores the owner's real choices.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Literal

from sam.storage.settings import OwnerSettingsStore

if TYPE_CHECKING:
    from sam.desktop.runtime import DesktopRuntime

VoiceIdentityMode = Literal["owner_verified", "development_bypass"]
OWNER_VERIFIED: VoiceIdentityMode = "owner_verified"
DEVELOPMENT_BYPASS: VoiceIdentityMode = "development_bypass"

# Shown verbatim in Settings and logged once at startup.
BYPASS_NOTICE = "Development voice identity bypass enabled"

_log = logging.getLogger("sam.voice.identity_mode")


class DevelopmentVoiceSettings:
    """Owner settings for Development Voice Test Mode.

    Voice activation and spoken responses are SESSION-ONLY and default ON;
    every other setting (and every durable value) is delegated unchanged."""

    durable = False

    def __init__(self, inner: OwnerSettingsStore) -> None:
        self._inner = inner
        self._voice_activation = True
        self._voice_responses = True

    # -- session-only in test mode
    def voice_activation(self) -> bool:
        return self._voice_activation

    def set_voice_activation(self, value: bool) -> None:
        self._voice_activation = value

    def voice_responses(self) -> bool:
        return self._voice_responses

    def set_voice_responses(self, value: bool) -> None:
        self._voice_responses = value

    # -- delegated (external speech consent is NEVER defaulted on)
    def voice_external(self) -> bool:
        return self._inner.voice_external()

    def set_voice_external(self, value: bool) -> None:
        self._inner.set_voice_external(value)

    def scheduler_persistent(self) -> bool:
        return self._inner.scheduler_persistent()

    def set_scheduler_persistent(self, value: bool) -> None:
        self._inner.set_scheduler_persistent(value)

    def choice(self, key: str) -> str | None:
        return self._inner.choice(key)

    def set_choice(self, key: str, value: str | None) -> None:
        self._inner.set_choice(key, value)

    def revoked_bootstrap_grants(self) -> frozenset[str]:
        return self._inner.revoked_bootstrap_grants()

    def revoke_bootstrap_grant(self, identity: str) -> None:
        self._inner.revoke_bootstrap_grant(identity)


def owner_settings_for(
    mode: VoiceIdentityMode, inner: OwnerSettingsStore
) -> OwnerSettingsStore:
    if mode == DEVELOPMENT_BYPASS:
        _log.warning("%s: owner speaker verification is NOT enforced", BYPASS_NOTICE)
        return DevelopmentVoiceSettings(inner)
    return inner


def identity_bypass_applies(runtime: DesktopRuntime) -> bool:
    """True only in Development Voice Test Mode with NO active guest session.

    During Guest Mode the real speaker decision always runs, so a guest stays
    a guest (and test mode never turns a guest into the owner)."""

    if runtime.voice_identity_mode != DEVELOPMENT_BYPASS:
        return False
    identity = runtime.identity
    return identity is None or identity.guests.current() is None


__all__ = [
    "BYPASS_NOTICE",
    "DEVELOPMENT_BYPASS",
    "OWNER_VERIFIED",
    "DevelopmentVoiceSettings",
    "VoiceIdentityMode",
    "identity_bypass_applies",
    "owner_settings_for",
]
