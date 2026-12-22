"""Application configuration loaded from environment variables."""

import os
from functools import lru_cache
from typing import Literal

from pydantic import (
    AnyHttpUrl,
    Field,
    FiniteFloat,
    SecretStr,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict

from sam.core.deployment import DeploymentMode
from sam.models.openrouter_config import (
    DEFAULT_OPENROUTER_MODEL,
    validate_openrouter_model_id,
)


class Settings(BaseSettings):
    """Typed runtime settings for the Sam service."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_prefix="",
        case_sensitive=False,
        extra="ignore",
    )

    app_name: str = Field(default="Sam", min_length=1)
    app_env: str = Field(default="development", min_length=1)
    log_level: str = Field(default="INFO", min_length=1)
    api_host: str = Field(default="127.0.0.1", min_length=1)
    api_port: int = Field(default=8000, ge=1, le=65535)
    anthropic_api_key: SecretStr | None = None
    # Loaded here, at the trusted bootstrap boundary, so no provider ever
    # reads the ambient environment itself. There is deliberately NO Fish
    # base-URL setting: the Fish endpoint is pinned in sam.tts.fish_audio.
    fish_audio_api_key: SecretStr | None = None
    # Trusted voice configuration for the desktop bridge. A profile is only
    # built when BOTH the key and a voice reference are configured; neither
    # can ever be supplied by the UI, the LLM, or a request.
    fish_audio_voice_reference: str | None = None
    fish_audio_model: str = Field(default="s2.1-pro-free", min_length=1)
    # Optional PREMIUM voice (usage-based). Only with a Keychain key AND the
    # owner's explicit choice + external-speech consent; never automatic.
    elevenlabs_api_key: SecretStr | None = None
    # Optional Azure AI Speech key (Persian fa-IR neural voices; F0 free tier).
    azure_speech_key: SecretStr | None = None
    elevenlabs_voice_id: str | None = None
    elevenlabs_model: str = Field(default="eleven_v4_turbo", min_length=1)
    # OPTIONAL Persian speech (Gemini TTS). Off unless GEMINI_API_KEY is set
    # locally. There is deliberately NO endpoint or model setting: both are
    # pinned in sam.tts.gemini_tts. Free-tier only; Sam never enables billing
    # and never falls back to another (paid) provider.
    gemini_api_key: SecretStr | None = None
    # Explicit opt-in to OpenRouter's API billing. This credential may be set
    # in the owner's .env even in production; the endpoint stays pinned in
    # the adapter and no paid fallback is enabled by configuring it.
    openrouter_api_key: SecretStr | None = None
    openrouter_model: str = DEFAULT_OPENROUTER_MODEL
    # Speech synthesis uses the same OpenRouter key. STT and speaker
    # verification remain local and do not require hosted credentials.
    openrouter_tts_model: str = "openai/gpt-4o-mini-tts-2025-12-15"
    openrouter_tts_voice: str = Field(
        default="alloy", pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$"
    )
    # Phase 14: the owner's professional identity (sam.professional.identity).
    # Trusted LOCAL configuration only, never taken from a document, a model or
    # a request: the canonical name as it appears in author lists, plus any
    # aliases the owner explicitly approves (";"-separated, e.g. "J. Example").
    # Matching is exact (no surname-only, no guessed initials, no fuzzy match);
    # every name needs at least two words. Unset: no author position recorded.
    owner_name: str | None = Field(default=None, min_length=2, max_length=100)
    owner_name_aliases: str | None = Field(default=None, max_length=1_000)
    gemini_tts_voice: str = Field(default="Kore", min_length=1, max_length=24)
    # Multi-model router (Phase 13). The Claude provider uses the owner's own
    # Claude Code SUBSCRIPTION login, never an API key; there is deliberately no
    # direct OpenAI/xAI setting or paid-fallback switch. ``claude_code_executable``
    # is a trusted absolute path to a binary named ``claude`` (validated).
    claude_subscription_enabled: bool = True
    # On-device language model through a LOCAL Ollama server (127.0.0.1 only).
    # The desktop app turns it on; tests and servers keep it off.
    local_ai_enabled: bool = False
    # Owner-approved Mac application control (launch/open via /usr/bin/open,
    # PermissionEngine-checked). The desktop app turns it on.
    app_control_enabled: bool = False
    # Live web research through Sam's bounded fetcher (public pages only).
    # The desktop app turns it on; tests and servers stay offline.
    web_research_enabled: bool = False
    # DEVELOPMENT builds only: Sam's own repository for its bounded
    # self-improvement loop (compiled into a dev shell; unset otherwise).
    self_improvement_repo: str | None = None
    # Trusted deployment constraint (never prompt-controlled). The Claude
    # subscription provider works ONLY in owner_local mode.
    deployment_mode: DeploymentMode = DeploymentMode.OWNER_LOCAL
    claude_code_executable: str | None = None
    # Shared secret between the local backend and the desktop shell. When
    # unset the /desktop/v1 routes refuse every request (fail closed).
    desktop_bridge_token: SecretStr | None = None
    # Step-up secret required to approve a CRITICAL confirmation from the
    # desktop. Unset means CRITICAL actions cannot be approved from the UI at
    # all (fail closed: approve out-of-band or not at all).
    desktop_step_up_secret: SecretStr | None = None
    # Proactive Agent (Phase 15). OFF by default (fail closed): no background
    # scheduling runs until the owner turns it on, either here (trusted local
    # configuration) or from the owner-only Automations switch, which resets to
    # off on every restart. Turning it on grants no permission of any kind.
    proactive_scheduler_enabled: bool = False
    # Owner voice identity (Phase 12). Off unless explicitly enabled; the local
    # models are set up explicitly and never downloaded during a request.
    voice_identity_enabled: bool = False
    speaker_verification_threshold: float = Field(default=0.5, ge=0.3, le=0.9)
    # Trusted local selector only. A different model requires explicit owner
    # re-enrollment; existing secure profiles are preserved, never migrated.
    local_speaker_model: Literal["ecapa", "wespeaker"] = "ecapa"
    local_stt_model: Literal["small", "medium", "large-v3"] = "small"
    # The wake word ("Sam") only needs a short clip recognized fast; a smaller
    # pinned model keeps wake-to-greeting latency low. Conversation keeps
    # ``local_stt_model``.
    local_wake_model: Literal["base", "small"] = "base"
    # Knowledge Library semantic search with the LOCAL embedding model ("auto":
    # used when installed and verified; "off": keyword-only). There is no
    # external embedding provider setting: documents are never uploaded.
    knowledge_embeddings: Literal["auto", "off"] = "auto"
    # On-device neural voice (tiny-ava; Persian + English). "auto": used when
    # the owner has installed the verified model; never downloaded implicitly.
    local_neural_voice: Literal["auto", "off"] = "auto"
    # DEVELOPMENT VOICE TEST MODE (see sam.desktop.voice_mode). Trusted startup
    # configuration only; the packaged app passes it only from a build compiled
    # with SAM_DEV_VOICE_IDENTITY_BYPASS=1. Bypasses the owner SPEAKER decision
    # for ordinary voice turns and nothing else; never production security.
    voice_identity_mode: Literal["owner_verified", "development_bypass"] = (
        "owner_verified"
    )
    # Phase 17: durable local state. "auto" means SQLite in production
    # (APP_ENV=production) and in-memory otherwise (development, tests). The data
    # directory defaults to the platform application-data directory; it may be
    # overridden by trusted local configuration only (absolute path).
    sam_storage: Literal["auto", "memory", "sqlite"] = "auto"
    sam_data_dir: str | None = Field(default=None, max_length=1_000)
    # Credentials from the macOS Keychain: "auto" means on in production.
    # Explicit OpenRouter configuration takes precedence; other production
    # credentials remain Keychain-only. Failed lookups have no fallback.
    sam_keychain: Literal["auto", "on", "off"] = "auto"
    claude_model: str = Field(default="claude-sonnet-4-5", min_length=1)
    claude_base_url: AnyHttpUrl = Field(default=AnyHttpUrl("https://api.anthropic.com"))
    claude_timeout: FiniteFloat = Field(default=30.0, gt=0, le=300)
    claude_max_retries: int = Field(default=2, ge=0, le=3)

    @field_validator("anthropic_api_key")
    @classmethod
    def validate_api_key(cls, value: SecretStr | None) -> SecretStr | None:
        """Reject configured keys that contain no usable credential."""

        if value is not None and not value.get_secret_value().strip():
            raise ValueError("ANTHROPIC_API_KEY must not be blank")
        return value

    @field_validator("fish_audio_api_key")
    @classmethod
    def validate_fish_audio_api_key(cls, value: SecretStr | None) -> SecretStr | None:
        """Reject configured keys that contain no usable credential."""

        if value is not None and not value.get_secret_value().strip():
            raise ValueError("FISH_AUDIO_API_KEY must not be blank")
        return value

    @field_validator("elevenlabs_api_key")
    @classmethod
    def validate_elevenlabs_api_key(cls, value: SecretStr | None) -> SecretStr | None:
        """Reject configured keys that contain no usable credential."""

        if value is not None and not value.get_secret_value().strip():
            raise ValueError("ELEVENLABS_API_KEY must not be blank")
        return value

    @field_validator("azure_speech_key")
    @classmethod
    def validate_azure_speech_key(cls, value: SecretStr | None) -> SecretStr | None:
        """Reject configured keys that contain no usable credential."""

        if value is not None and not value.get_secret_value().strip():
            raise ValueError("AZURE_SPEECH_KEY must not be blank")
        return value

    @field_validator("gemini_api_key")
    @classmethod
    def validate_gemini_api_key(cls, value: SecretStr | None) -> SecretStr | None:
        """Reject configured keys that contain no usable credential."""

        if value is not None and not value.get_secret_value().strip():
            raise ValueError("GEMINI_API_KEY must not be blank")
        return value

    @field_validator("openrouter_api_key")
    @classmethod
    def validate_openrouter_api_key(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None and not value.get_secret_value().strip():
            raise ValueError("OPENROUTER_API_KEY must not be blank")
        return value

    @field_validator("openrouter_model", "openrouter_tts_model")
    @classmethod
    def validate_openrouter_model(cls, value: str) -> str:
        return validate_openrouter_model_id(value)

    @field_validator("desktop_bridge_token")
    @classmethod
    def validate_desktop_bridge_token(cls, value: SecretStr | None) -> SecretStr | None:
        """Require a token long enough to resist guessing by a local process."""

        if value is not None and len(value.get_secret_value().strip()) < 32:
            raise ValueError("DESKTOP_BRIDGE_TOKEN must be at least 32 characters")
        return value

    @field_validator("desktop_step_up_secret")
    @classmethod
    def validate_desktop_step_up_secret(
        cls, value: SecretStr | None
    ) -> SecretStr | None:
        """A short step-up secret is no stronger than a click."""

        if value is not None and len(value.get_secret_value()) < 16:
            raise ValueError("DESKTOP_STEP_UP_SECRET must be at least 16 characters")
        return value

    @model_validator(mode="after")
    def validate_step_up_is_distinct_from_bridge_token(self) -> "Settings":
        """The step-up secret proves a human is present; the bridge token only
        proves the caller is the local shell. They must never be the same."""

        token, step_up = self.desktop_bridge_token, self.desktop_step_up_secret
        if (
            token is not None
            and step_up is not None
            and token.get_secret_value() == step_up.get_secret_value()
        ):
            raise ValueError(
                "DESKTOP_STEP_UP_SECRET must differ from DESKTOP_BRIDGE_TOKEN"
            )
        return self

    @field_validator("sam_data_dir")
    @classmethod
    def validate_data_dir(cls, value: str | None) -> str | None:
        """A relative data directory would depend on the working directory
        (and could land inside the repository)."""

        if value is None or not value.strip():
            return None  # unset: the platform application-data directory
        if not value.startswith("/"):
            raise ValueError("SAM_DATA_DIR must be an absolute path")
        return value

    @property
    def is_production(self) -> bool:
        return self.app_env.strip().lower() == "production"

    @property
    def storage_backend(self) -> Literal["memory", "sqlite"]:
        if self.sam_storage == "auto":
            return "sqlite" if self.is_production else "memory"
        return self.sam_storage

    @property
    def keychain_enabled(self) -> bool:
        if self.sam_keychain == "auto":
            return self.is_production
        return self.sam_keychain == "on"

    @field_validator("claude_model")
    @classmethod
    def validate_claude_model(cls, value: str) -> str:
        """Reject blank or whitespace-only model identifiers."""

        if not value.strip():
            raise ValueError("CLAUDE_MODEL must not be blank")
        return value.strip()

    @field_validator("claude_base_url")
    @classmethod
    def validate_claude_base_url(cls, value: AnyHttpUrl) -> AnyHttpUrl:
        """Require an explicit HTTPS provider endpoint."""

        if value.scheme != "https":
            raise ValueError("CLAUDE_BASE_URL must use HTTPS")
        return value


@lru_cache
def get_settings() -> Settings:
    """Return the process-wide settings instance."""

    # The packaged launcher supplies a deliberately small trusted environment.
    # Its working directory must never become an implicit configuration source.
    # Explicit owner-selected OpenRouter configuration is loaded separately by
    # sam.system.backend, with its own narrow allowlist.
    if os.environ.get("SAM_PACKAGED_BACKEND") == "1":
        return Settings(_env_file=None)  # type: ignore[call-arg]
    return Settings()
