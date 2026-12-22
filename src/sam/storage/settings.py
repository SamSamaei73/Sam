"""Owner settings that are INTENTIONALLY persistent, and nothing else.

* ``proactive.scheduler.persistent``: whether background scheduling resumes
  after a restart. Absent (fresh install, and every migrated database) means
  OFF. It is set only when the owner explicitly asks the scheduler to stay on
  across restarts, and cleared whenever the owner turns scheduling off.
* ``voice.activation``: hands-free wake-word listening ("Sam"). Absent means
  OFF. Only the owner can change it (never a guest, the model or remote
  content). Turning it on grants no permission: it only lets Sam listen
  LOCALLY for its name.
* revoked bootstrap grants: when the owner revokes one of the desktop's
  trusted default grants, that choice survives a restart (otherwise a restart
  would silently hand back access the owner removed).
* ``voice.responses`` and ``voice.external_speech``: explicit owner consent
  for scoped assistant speech. Both default OFF. Only SamSpeechService may
  use these flags to create SPEECH_SYNTHESIS grants for a trusted voice;
  they cannot authorize other resources, guest speech or arbitrary text.

Session grants, one-time confirmations and step-up state are never persisted.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Protocol

from sam.storage.database import Database

SCHEDULER_PERSISTENT = "proactive.scheduler.persistent"
VOICE_ACTIVATION = "voice.activation"
VOICE_RESPONSES = "voice.responses"
VOICE_EXTERNAL = "voice.external_speech"

# Enumerated owner choices. Every key has a FIXED set of allowed values here, in
# code: a stored value outside that set (tampering, an old build) reads back as
# the default, and writing one raises. Nothing a prompt or provider says can
# reach this table; only owner-bound Desktop routes call ``set_choice``.
CHOICES: dict[str, tuple[str, ...]] = {
    "model.reasoning_mode": ("balanced", "fast", "deep"),
    "voice.provider": ("local", "premium"),
    "voice.rate": ("normal", "relaxed", "brisk"),
    "voice.style": ("conversational", "neutral", "expressive"),
    "voice.barge_in": ("on", "off"),
    "voice.premium_vendor": ("elevenlabs", "openai"),
    # Voice Lab: the voice for each language. The FIRST value is the default
    # and is always LOCAL and free; cloud voices need the owner's key and
    # external-speech consent, and are never selected automatically.
    "voice.en_voice": ("macos-samantha", "tiny-ava-maya", "azure-ava", "elevenlabs"),
    "voice.fa_voice": ("tiny-ava-mana", "azure-dilara", "azure-farid", "elevenlabs"),
    # Language lock: the default conversation language (auto = English or
    # Persian, following the owner) and whether an EXPLICIT owner request may
    # add one temporary language to the current conversation (never saved).
    "language.default": ("auto", "en", "fa"),
    "language.allow_temporary": ("on", "off"),
    # CDI: in-app control (mouse/keyboard/playback) and Power User mode.
    "apps.control": ("off", "on"),
    "apps.power_user": ("off", "on"),
    # Local Creative Mode: owner-selected ON-DEVICE image generation. Never
    # switched on by a model, a prompt or another provider's refusal.
    "image.creative_mode": ("off", "on"),
    "image.resolution": ("1024x1024", "768x768", "1024x768", "768x1024", "512x512"),
    # Personal Life Memory. Personal Reflection Memory (feelings, personal
    # situations) is the owner's choice and starts OFF; Temporary conversation
    # creates no new long-term memory while ON.
    "memory.personal_reflection": ("off", "on"),
    "memory.temporary": ("off", "on"),
    "memory.temporary_uses_memory": ("on", "off"),
    # How much Sam says by default. Concise: 1-4 short sentences or a short
    # action confirmation; detail only when the owner asks for it.
    "response.style": ("concise", "balanced", "detailed"),
    "web.research": ("on", "off"),
    # Local AI: where Sam's language model runs, and which on-device model.
    "model.routing_mode": ("auto", "cloud_best", "local_private", "offline_only"),
    "model.local_model": (
        "auto",
        "qwen3.5:2b",
        "qwen3.5:4b",
        "qwen3.5:9b",
        "llama3.2:3b",
        "llama3.1:8b",
    ),
    "voice.azure_region": (
        "none",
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
    ),
}
# Free-form but bounded choices (validated by their owner module).
TEXT_CHOICES = frozenset(
    {"voice.local_voice", "voice.premium_voice", "control.requested"}
)
MAX_TEXT_CHOICE = 120


def _valid_choice(key: str, value: str) -> bool:
    if key in CHOICES:
        return value in CHOICES[key]
    return (
        key in TEXT_CHOICES
        and 0 < len(value) <= MAX_TEXT_CHOICE
        and value.isprintable()
    )


class OwnerSettingsStore(Protocol):
    def scheduler_persistent(self) -> bool: ...
    def set_scheduler_persistent(self, value: bool) -> None: ...
    def voice_activation(self) -> bool: ...
    def set_voice_activation(self, value: bool) -> None: ...
    def voice_responses(self) -> bool: ...
    def set_voice_responses(self, value: bool) -> None: ...
    def voice_external(self) -> bool: ...
    def set_voice_external(self, value: bool) -> None: ...
    def revoked_bootstrap_grants(self) -> frozenset[str]: ...
    def revoke_bootstrap_grant(self, identity: str) -> None: ...
    def choice(self, key: str) -> str | None: ...
    def set_choice(self, key: str, value: str | None) -> None: ...


class InMemoryOwnerSettings:
    """Development / tests: nothing survives a restart (scheduler OFF)."""

    durable = False

    def __init__(self) -> None:
        self._choices: dict[str, str] = {}
        self._scheduler = False
        self._voice_activation = False
        self._voice_responses = False
        self._voice_external = False
        self._revoked: set[str] = set()

    def scheduler_persistent(self) -> bool:
        return self._scheduler

    def set_scheduler_persistent(self, value: bool) -> None:
        self._scheduler = value

    def voice_activation(self) -> bool:
        return self._voice_activation

    def set_voice_activation(self, value: bool) -> None:
        self._voice_activation = value

    def revoked_bootstrap_grants(self) -> frozenset[str]:
        return frozenset(self._revoked)

    def voice_responses(self) -> bool:
        return self._voice_responses

    def set_voice_responses(self, value: bool) -> None:
        self._voice_responses = value

    def voice_external(self) -> bool:
        return self._voice_external

    def set_voice_external(self, value: bool) -> None:
        self._voice_external = value

    def revoke_bootstrap_grant(self, identity: str) -> None:
        self._revoked.add(identity)

    def choice(self, key: str) -> str | None:
        value = self._choices.get(key)
        if value is None:
            return CHOICES[key][0] if key in CHOICES else None
        return value

    def set_choice(self, key: str, value: str | None) -> None:
        if key not in CHOICES and key not in TEXT_CHOICES:
            raise ValueError("unknown owner choice")
        if value is None:
            self._choices.pop(key, None)
            return
        if not _valid_choice(key, value):
            raise ValueError("invalid owner choice")
        self._choices[key] = value


class SQLiteOwnerSettings:
    durable = True

    def __init__(self, db: Database) -> None:
        self._db = db

    def _flag(self, key: str) -> bool:
        rows = self._db.query("SELECT value FROM owner_settings WHERE key = ?", (key,))
        return bool(rows) and rows[0][0] == "true"

    def _set_flag(self, key: str, value: bool) -> None:
        self._db.execute(
            "INSERT INTO owner_settings (key, value, updated_at) VALUES (?, ?, ?)"
            " ON CONFLICT (key) DO UPDATE SET value = excluded.value,"
            " updated_at = excluded.updated_at",
            (key, "true" if value else "false", _now()),
        )

    def scheduler_persistent(self) -> bool:
        return self._flag(SCHEDULER_PERSISTENT)

    def set_scheduler_persistent(self, value: bool) -> None:
        self._set_flag(SCHEDULER_PERSISTENT, value)

    def voice_activation(self) -> bool:
        return self._flag(VOICE_ACTIVATION)

    def set_voice_activation(self, value: bool) -> None:
        self._set_flag(VOICE_ACTIVATION, value)

    def voice_responses(self) -> bool:
        return self._flag(VOICE_RESPONSES)

    def set_voice_responses(self, value: bool) -> None:
        self._set_flag(VOICE_RESPONSES, value)

    def voice_external(self) -> bool:
        return self._flag(VOICE_EXTERNAL)

    def set_voice_external(self, value: bool) -> None:
        self._set_flag(VOICE_EXTERNAL, value)

    def choice(self, key: str) -> str | None:
        if key not in CHOICES and key not in TEXT_CHOICES:
            return None
        rows = self._db.query("SELECT value FROM owner_settings WHERE key = ?", (key,))
        value = str(rows[0][0]) if rows else None
        if value is None or not _valid_choice(key, value):
            return CHOICES[key][0] if key in CHOICES else None
        return value

    def set_choice(self, key: str, value: str | None) -> None:
        if key not in CHOICES and key not in TEXT_CHOICES:
            raise ValueError("unknown owner choice")
        if value is None:
            self._db.execute("DELETE FROM owner_settings WHERE key = ?", (key,))
            return
        if not _valid_choice(key, value):
            raise ValueError("invalid owner choice")
        self._db.execute(
            "INSERT INTO owner_settings (key, value, updated_at) VALUES (?, ?, ?)"
            " ON CONFLICT (key) DO UPDATE SET value = excluded.value,"
            " updated_at = excluded.updated_at",
            (key, value, _now()),
        )

    def revoked_bootstrap_grants(self) -> frozenset[str]:
        rows = self._db.query("SELECT identity FROM revoked_bootstrap_grants")
        return frozenset(str(r[0]) for r in rows)

    def revoke_bootstrap_grant(self, identity: str) -> None:
        self._db.execute(
            "INSERT INTO revoked_bootstrap_grants (identity, revoked_at)"
            " VALUES (?, ?) ON CONFLICT (identity) DO NOTHING",
            (identity[:300], _now()),
        )


def _now() -> str:
    return datetime.now(UTC).isoformat()


__all__ = [
    "CHOICES",
    "SCHEDULER_PERSISTENT",
    "TEXT_CHOICES",
    "VOICE_ACTIVATION",
    "InMemoryOwnerSettings",
    "OwnerSettingsStore",
    "SQLiteOwnerSettings",
]
