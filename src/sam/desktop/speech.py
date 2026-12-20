"""Owner-approved Sam speech; bounded, single-use tickets contain trusted text.

The webview cannot submit text, a provider, a principal or a grant to this path.
Only a fixed preview/greeting or a verified owner's AgentCore reply is queued.
Native playback uses Sam's existing macOS voice; cloud output uses TTSGateway.
"""

from __future__ import annotations

import base64
import time
from collections import OrderedDict
from dataclasses import dataclass
from threading import RLock
from typing import TYPE_CHECKING, Literal
from uuid import uuid4

from pydantic import BaseModel, Field

from sam.desktop.models import OperationResult, SpeakResponse
from sam.language.catalog import LanguageCode
from sam.language.lock import DEFAULT_ALLOWED, reply_violation
from sam.models.models import PrivacyClass
from sam.models.policies import PrivacyPolicy
from sam.permissions.models import (
    PermissionAction,
    PermissionGrant,
    PermissionRequest,
    PermissionResource,
    PermissionScope,
)
from sam.system.local_voice import InstalledVoiceCatalog
from sam.tts.models import SynthesisRequest, TrustedVoiceProfile, TTSStatus
from sam.tts.validation import validate_text
from sam.voice.speaking_style import prepare_for_voice, speech_language

if TYPE_CHECKING:
    from sam.desktop.runtime import DesktopRuntime

PREVIEW = {
    "en": "Hi, I'm Sam. I'm ready to help.",
    "fa": "سلام، من سام هستم. آماده‌ام کمکت کنم.",
}
GREETING = {"en": "Hi, I'm listening.", "fa": "سلام، گوش می‌دم."}
# Voice Lab previews: the same fixed phrases for every voice (fair comparison).
LAB_PREVIEW = {
    "en": "Hi, I'm Sam. I'm happy to hear your voice. Ask me anything.",
    "fa": "سلام، من سام هستم. خوشحالم که صدات رو می‌شنوم. اگر سوالی داری، بپرس.",
}

VoiceKind = Literal["macos", "neural", "cloud"]


@dataclass(frozen=True)
class VoiceOption:
    """One entry of Sam's FIXED voice catalog (code constant, never input)."""

    voice_id: str
    language: str
    provider_label: str
    voice_label: str
    kind: VoiceKind
    cost: Literal["local_free", "cloud_free_tier", "usage"]
    profile: str  # trusted profile id (cloud) / local profile name
    neural_voice: str | None = None


VOICE_OPTIONS: tuple[VoiceOption, ...] = (
    VoiceOption("macos-samantha", "en", "macOS", "Samantha", "macos", "local_free",
                "sam-local-en"),
    VoiceOption("tiny-ava-maya", "en", "tiny-ava (on this Mac)", "Maya", "neural",
                "local_free", "tiny-ava-maya", "maya"),
    VoiceOption("azure-ava", "en", "Azure AI Speech", "Ava", "cloud",
                "cloud_free_tier", "sam_azure_en_ava"),
    VoiceOption("elevenlabs", "en", "ElevenLabs", "Premium", "cloud", "usage",
                "sam_premium"),
    VoiceOption("tiny-ava-mana", "fa", "tiny-ava (on this Mac)", "Mana", "neural",
                "local_free", "tiny-ava-mana", "mana"),
    VoiceOption("azure-dilara", "fa", "Azure AI Speech", "Dilara", "cloud",
                "cloud_free_tier", "sam_azure_fa_dilara"),
    VoiceOption("azure-farid", "fa", "Azure AI Speech", "Farid", "cloud",
                "cloud_free_tier", "sam_azure_fa_farid"),
    VoiceOption("elevenlabs", "fa", "ElevenLabs", "Premium", "cloud", "usage",
                "sam_premium"),
)  # fmt: skip
LOCAL_DEFAULT = {"en": "macos-samantha", "fa": "tiny-ava-mana"}
NEURAL_PROVIDER = "sam-neural"
_NEURAL_SPEED = {"relaxed": 0.92, "normal": 1.0, "brisk": 1.1}


def voice_option(voice_id: str, language: str) -> VoiceOption | None:
    for option in VOICE_OPTIONS:
        if option.voice_id == voice_id and option.language == language:
            return option
    return None


class SamVoiceStatus(BaseModel):
    state: Literal[
        "SAM_VOICE_READY",
        "SAM_VOICE_NOT_CONFIGURED",
        "SAM_VOICE_PROVIDER_UNAVAILABLE",
        "SAM_VOICE_PERMISSION_REQUIRED",
    ]
    reason_code: str | None = None
    enabled: bool
    external_approved: bool
    provider: str | None = None
    profile: str | None = None
    voice_name: str | None = None
    language: LanguageCode
    external: bool = False
    # Owner voice choices and honest cost labels (display only).
    voice_choice: Literal["local", "premium"] = "local"
    premium_available: bool = False
    premium_vendor: str | None = None
    rate: Literal["relaxed", "normal", "brisk"] = "normal"
    cost_class: Literal["local", "usage", "none"] = "none"
    # The Voice Lab voice actually used for this language (may be the local
    # default when the chosen voice is unavailable), and the owner's choice.
    voice_id: str | None = None
    chosen_voice: str | None = None


LabState = Literal[
    "ready",
    "not_installed",
    "installing",
    "not_configured",
    "needs_region",
    "unavailable",
]


class VoiceLabOption(BaseModel):
    voice_id: str
    language: LanguageCode
    provider: str
    voice: str
    location: Literal["local", "cloud"]
    cost: Literal["local_free", "cloud_free_tier", "usage"]
    state: LabState
    selected: bool
    in_use: bool


class VoiceLabResponse(BaseModel):
    options: list[VoiceLabOption]
    region: str | None = None
    regions: list[str]
    external_approved: bool
    enabled: bool
    install_state: Literal["idle", "installing", "ready", "failed"] = "idle"
    attribution: str


class SpeechTicketResponse(OperationResult):
    speech_id: str | None = None


class SpeechPlaybackResponse(SpeakResponse):
    kind: Literal["local", "audio"] | None = None
    # Returned only to the trusted native shell, which consumes it for playback.
    text: str | None = Field(default=None, repr=False)
    language: LanguageCode | None = None
    # Local voice speaking rate in words per minute (from the owner's choice).
    rate: int | None = None


@dataclass(repr=False)
class _Ticket:
    text: str
    language: LanguageCode
    provider: str
    profile: str
    external: bool
    expires: float
    privacy: PrivacyClass
    kind: VoiceKind = "macos"
    neural_voice: str | None = None
    override: str | None = None  # a Voice Lab preview of one specific voice


PREMIUM_PROFILE = "sam_premium"
_RATE_NAMES: dict[str, Literal["relaxed", "normal", "brisk"]] = {
    "relaxed": "relaxed",
    "normal": "normal",
    "brisk": "brisk",
}
_RATE_WPM = {"relaxed": 165, "normal": 182, "brisk": 200}


class SamSpeechService:
    def __init__(self, runtime: DesktopRuntime) -> None:
        self.runtime = runtime
        self._lock = RLock()
        self._tickets: OrderedDict[str, _Ticket] = OrderedDict()
        self._grants: dict[tuple[str, str], str] = {}
        self._catalog = InstalledVoiceCatalog()
        self._generation = 0
        self._install_state: Literal["idle", "installing", "ready", "failed"] = "idle"

    def local_voice(self, language: str) -> str | None:
        return self._catalog.voice(language)

    def local_rate(self) -> int:
        return _RATE_WPM.get(self._choice("voice.rate", "normal"), 182)

    def _local_voice_fallback(
        self, ticket: _Ticket, speech_id: str
    ) -> SpeechPlaybackResponse | None:
        if self.local_voice(ticket.language) is None:
            return None
        scope = PermissionScope(
            segments=("assistant", "macos-system", f"sam-local-{ticket.language}")
        )
        key = ("macos-system", f"sam-local-{ticket.language}")
        if key not in self._grants:
            grant_id = "sam-speech-" + uuid4().hex
            now = self.runtime.clock()
            self.runtime.grants.create_grant(
                PermissionGrant(
                    grant_id=grant_id,
                    principal=self.runtime.principal,
                    resource=PermissionResource.SPEECH_SYNTHESIS,
                    action=PermissionAction.SEND,
                    scope=scope,
                    created_at=now,
                    updated_at=now,
                    metadata={"origin": "owner_speech_mode"},
                )
            )
            self._grants[key] = grant_id
        decision = self.runtime.permissions.evaluate(
            PermissionRequest(
                principal=self.runtime.principal,
                resource=PermissionResource.SPEECH_SYNTHESIS,
                action=PermissionAction.SEND,
                scope=scope,
                target="Sam voice output",
                correlation_id=speech_id,
            )
        )
        if decision.outcome.value != "allow":
            return None
        self.runtime.activity.add("speech", "Premium voice failed", "local voice used")
        return SpeechPlaybackResponse(
            status="ok",
            kind="local",
            reason_code="local_voice_fallback",
            text=ticket.text,
            language=ticket.language,
            rate=self.local_rate(),
        )

    def _choice(self, key: str, default: str) -> str:
        reader = getattr(self.runtime.owner_settings, "choice", None)
        try:
            return str(reader(key)) if reader is not None else default
        except Exception:
            return default

    def _premium(self, language: str) -> TrustedVoiceProfile | None:
        profiles = self.runtime.speech_profiles
        if profiles is None:
            return None
        for candidate in profiles.list_profiles():
            if (
                candidate.enabled
                and candidate.profile_id == PREMIUM_PROFILE
                and language
                in self.runtime.speech_profile_languages.get(
                    candidate.profile_id, frozenset()
                )
            ):
                return candidate
        return None

    # ---------------------------------------------------------- routing

    def speed(self) -> float:
        return _NEURAL_SPEED.get(self._choice("voice.rate", "normal"), 1.0)

    def chosen_voice(self, language: str) -> str | None:
        default = LOCAL_DEFAULT.get(language)
        if default is None:
            return None
        chosen = self._choice(f"voice.{language}_voice", default)
        if (
            chosen == default
            and language == "en"
            and self._choice("voice.provider", "local") == "premium"
        ):
            chosen = "elevenlabs"  # the earlier "Premium voice" choice
        return chosen if voice_option(chosen, language) else default

    def available(self, option: VoiceOption) -> bool:
        if option.kind == "macos":
            return self.local_voice(option.language) is not None
        if option.kind == "neural":
            engine = getattr(self.runtime, "neural_voice", None)
            return engine is not None and engine.available()
        profiles = self.runtime.speech_profiles
        if profiles is None:
            return False
        return any(
            p.enabled
            and p.profile_id == option.profile
            and option.language
            in self.runtime.speech_profile_languages.get(p.profile_id, frozenset())
            for p in profiles.list_profiles()
        )

    def route(self, language: str, override: str | None = None) -> VoiceOption | None:
        """The owner's chosen voice for ``language`` when it is available,
        else that language's LOCAL default, else nothing. A cloud or paid
        voice is used only when the owner chose it: never as a fallback.
        ``override`` (a Voice Lab preview) names one exact voice, no fallback."""

        if override is not None:
            option = voice_option(override, language)
            return option if option is not None and self.available(option) else None
        chosen = self.chosen_voice(language)
        candidates = [chosen, LOCAL_DEFAULT.get(language)]
        for voice_id in dict.fromkeys(c for c in candidates if c):
            option = voice_option(voice_id, language)
            if option is not None and self.available(option):
                return option
        # Any installed macOS voice for this language (local and free).
        name = self.local_voice(language)
        if name is not None:
            return VoiceOption(
                f"macos-{language}",
                language,
                "macOS",
                name,
                "macos",
                "local_free",
                f"sam-local-{language}",
            )
        return None

    def _provider_profile(self, option: VoiceOption) -> tuple[str, str]:
        if option.kind == "macos":
            return "macos-system", f"sam-local-{option.language}"
        if option.kind == "neural":
            return NEURAL_PROVIDER, option.profile
        profiles = self.runtime.speech_profiles
        assert profiles is not None
        for p in profiles.list_profiles():
            if p.profile_id == option.profile:
                return p.provider_id, p.profile_id
        raise LookupError("voice profile vanished")

    def _spoken_language(self, text: str, language: LanguageCode) -> LanguageCode:
        spoken = speech_language(text, language)
        return "fa" if spoken == "fa" else ("en" if spoken == "en" else language)

    def _play_neural(
        self, ticket: _Ticket, speech_id: str, generation: int
    ) -> SpeechPlaybackResponse:
        """On-device neural voice: synthesized here, never leaves the Mac."""

        engine = getattr(self.runtime, "neural_voice", None)
        try:
            if engine is None or ticket.neural_voice is None:
                raise RuntimeError("local voice unavailable")
            audio = engine.synthesize(ticket.text, ticket.neural_voice, self.speed())
        except Exception:
            local = self._local_voice_fallback(ticket, speech_id)
            if local is not None:
                return local
            return SpeechPlaybackResponse(
                status="failed", reason_code="local_voice_unavailable"
            )
        with self._lock:
            if (
                generation != self._generation
                or not self.runtime.owner_settings.voice_responses()
            ):
                return SpeechPlaybackResponse(
                    status="denied", reason_code="automatic_speech_off"
                )
        self.runtime.activity.add("speech", "Sam speech authorized", "on-device")
        return SpeechPlaybackResponse(
            status="ok",
            kind="audio",
            language=ticket.language,
            audio_base64=base64.b64encode(audio).decode("ascii"),
            audio_format="wav",
            byte_length=len(audio),
        )

    # ---------------------------------------------------------- Voice Lab

    def voice_lab(self) -> VoiceLabResponse:
        from sam.tts.azure import AZURE_REGIONS
        from sam.voice_local.neural_tts import ATTRIBUTION

        region = self._choice("voice.azure_region", "none")
        keys = getattr(self.runtime.settings, "azure_speech_key", None) is not None
        options = []
        for option in VOICE_OPTIONS:
            ready = self.available(option)
            state: LabState
            if ready:
                state = "ready"
            elif option.kind == "macos":
                state = "unavailable"
            elif option.kind == "neural":
                state = (
                    "installing"
                    if self._install_state == "installing"
                    else "not_installed"
                    if getattr(self.runtime, "neural_voice", None) is not None
                    else "unavailable"
                )
            elif option.voice_id.startswith("azure") and keys and region == "none":
                state = "needs_region"
            else:
                state = "not_configured"
            options.append(
                VoiceLabOption(
                    voice_id=option.voice_id,
                    language=option.language,
                    provider=option.provider_label,
                    voice=option.voice_label,
                    location="local" if option.kind != "cloud" else "cloud",
                    cost=option.cost,
                    state=state,
                    selected=self.chosen_voice(option.language) == option.voice_id,
                    in_use=(
                        (route := self.route(option.language)) is not None
                        and route.voice_id == option.voice_id
                    ),
                )
            )
        return VoiceLabResponse(
            options=options,
            region=region if region in AZURE_REGIONS else None,
            regions=list(AZURE_REGIONS),
            external_approved=self.runtime.owner_settings.voice_external(),
            enabled=self.runtime.owner_settings.voice_responses(),
            install_state=self._install_state,
            attribution=ATTRIBUTION,
        )

    def choose_voice(self, language: str, voice_id: str) -> bool:
        """Owner choice from the closed catalog. Choosing a cloud voice never
        grants consent: external speech stays a separate owner switch."""

        if voice_option(voice_id, language) is None:
            return False
        setter = getattr(self.runtime.owner_settings, "set_choice", None)
        if setter is None:
            return False
        with self._lock:
            self._generation += 1
            setter(f"voice.{language}_voice", voice_id)
            if language == "en" and voice_id != "elevenlabs":
                setter("voice.provider", "local")
            self._tickets.clear()
        self.runtime.activity.add(
            "speech", "Sam voice chosen", f"{language}: {voice_id}"
        )
        return True

    def set_region(self, region: str) -> bool:
        setter = getattr(self.runtime.owner_settings, "set_choice", None)
        if setter is None:
            return False
        try:
            setter("voice.azure_region", region)
        except ValueError:
            return False
        return True

    def install_neural(self) -> None:
        """Owner-started download of the pinned, hash-verified on-device voice
        (model files only; no text is sent anywhere)."""

        engine = getattr(self.runtime, "neural_voice", None)
        if engine is None or engine.available():
            return
        with self._lock:
            if self._install_state == "installing":
                return
            self._install_state = "installing"

        def work() -> None:
            from sam.voice_local.install import _HttpxSource, install_models
            from sam.voice_local.neural_tts import TINY_AVA_MODEL
            from sam.voice_local.registry import default_model_root

            try:
                source = _HttpxSource()
                try:
                    install_models((TINY_AVA_MODEL,), default_model_root(), source)
                finally:
                    source.close()
                engine.reset()
                self._install_state = "ready" if engine.available() else "failed"
            except Exception:  # noqa: BLE001 - reason code only
                self._install_state = "failed"
            self.runtime.activity.add(
                "speech", "On-device voice install", self._install_state
            )

        import threading

        threading.Thread(target=work, name="neural-voice-install", daemon=True).start()

    def status(
        self, language: LanguageCode, override: str | None = None
    ) -> SamVoiceStatus:
        settings = self.runtime.owner_settings
        choice = self._choice("voice.provider", "local")
        premium = self._premium(language)
        chosen = self.chosen_voice(language)
        route = self.route(language, override)
        voice: str | None = None
        provider = profile = None
        external = False
        if route is not None:
            provider, profile = self._provider_profile(route)
            voice = (
                self.local_voice(language)
                if route.kind == "macos"
                else route.profile
                if route.kind == "cloud"
                else route.voice_label
            )
            external = route.kind == "cloud"
        if (
            voice is None
            and override is None
            and self.runtime.speech_profiles is not None
        ):
            for candidate in self.runtime.speech_profiles.list_profiles():
                if (
                    candidate.enabled
                    and language
                    in self.runtime.speech_profile_languages.get(
                        candidate.profile_id, frozenset()
                    )
                ):
                    provider, profile = candidate.provider_id, candidate.profile_id
                    voice, external = candidate.profile_id, True
                    break
        state: SamVoiceStatus = SamVoiceStatus(
            state="SAM_VOICE_READY",
            enabled=settings.voice_responses(),
            external_approved=settings.voice_external(),
            provider=provider,
            profile=profile,
            voice_name=voice,
            language=language,
            external=external,
            voice_choice="premium" if choice == "premium" else "local",
            premium_available=premium is not None,
            premium_vendor=premium.provider_id if premium is not None else None,
            rate=_RATE_NAMES.get(self._choice("voice.rate", "normal"), "normal"),
            cost_class="usage" if external else ("local" if provider else "none"),
            voice_id=route.voice_id if route is not None else None,
            chosen_voice=chosen,
        )
        if provider is None:
            state.state = (
                "SAM_VOICE_PROVIDER_UNAVAILABLE"
                if self._catalog.failed
                else "SAM_VOICE_NOT_CONFIGURED"
            )
            state.reason_code = (
                "local_voice_unavailable"
                if self._catalog.failed
                else "speech_language_unavailable"
            )
        elif not state.enabled or (external and not state.external_approved):
            state.state = "SAM_VOICE_PERMISSION_REQUIRED"
            state.reason_code = (
                "external_speech_consent_required"
                if external and not state.external_approved
                else "automatic_speech_off"
            )
        return state

    def configure(
        self,
        enabled: bool,
        external_approved: bool,
        *,
        provider: str | None = None,
        rate: str | None = None,
    ) -> None:
        with self._lock:
            self._generation += 1
            self.runtime.owner_settings.set_voice_responses(enabled)
            self.runtime.owner_settings.set_voice_external(external_approved)
            setter = getattr(self.runtime.owner_settings, "set_choice", None)
            if setter is not None:
                if provider is not None:
                    setter("voice.provider", provider)
                if rate is not None:
                    setter("voice.rate", rate)
            self._tickets.clear()
            for grant_id in self._grants.values():
                self.runtime.grants.revoke_grant(grant_id, now=self.runtime.clock())
            self._grants.clear()
        self.runtime.activity.add(
            "speech", "Automatic Sam speech", "on" if enabled else "off"
        )

    def queue(
        self,
        text: str,
        language: LanguageCode,
        *,
        privacy: PrivacyClass = PrivacyClass.NORMAL,
        voice_id: str | None = None,
    ) -> SpeechTicketResponse:
        with self._lock:
            # The voice follows the language the text is WRITTEN in, not the
            # turn's language: a Persian reply is never handed to Samantha
            # (which drops every Persian letter and voices only the pauses).
            # Language lock: Sam's voices speak English and Persian only. Text
            # written in any other language (an unrequested switch, or a
            # temporary language the owner asked for) is never handed to a
            # voice, which would mispronounce it. The text stays on screen.
            if reply_violation(text, DEFAULT_ALLOWED):
                return SpeechTicketResponse(
                    status="denied", reason_code="language_not_allowed"
                )
            if voice_id is None:
                language = self._spoken_language(text, language)
            status = self.status(language, voice_id)
            if status.state != "SAM_VOICE_READY":
                return SpeechTicketResponse(
                    status="denied", reason_code=status.reason_code
                )
            if (
                self.runtime.identity is not None
                and self.runtime.identity.guests.current() is not None
            ):
                return SpeechTicketResponse(
                    status="denied", reason_code="guest_not_allowed"
                )
            try:
                clean = validate_text(prepare_for_voice(text, language))
                if len(clean) > 8_000:
                    raise ValueError("speech length")
            except Exception:
                return SpeechTicketResponse(
                    status="denied", reason_code="speech_content_withheld"
                )
            privacy = PrivacyPolicy().classify((clean,), declared=privacy)
            if status.external and privacy >= PrivacyClass.PRIVATE:
                return SpeechTicketResponse(
                    status="denied", reason_code="private_speech_withheld"
                )
            assert status.provider is not None and status.profile is not None
            route = self.route(language, voice_id)
            speech_id = uuid4().hex
            self._tickets[speech_id] = _Ticket(
                clean,
                language,
                status.provider,
                status.profile,
                status.external,
                time.monotonic() + 60,
                privacy,
                kind=(
                    route.kind
                    if route is not None and status.voice_id == route.voice_id
                    else ("cloud" if status.external else "macos")
                ),
                neural_voice=route.neural_voice if route is not None else None,
                override=voice_id,
            )
            while len(self._tickets) > 32:
                self._tickets.popitem(last=False)
            return SpeechTicketResponse(status="ok", speech_id=speech_id)

    def play(self, speech_id: str) -> SpeechPlaybackResponse:
        with self._lock:
            generation = self._generation
            if (
                self.runtime.identity is not None
                and self.runtime.identity.guests.current() is not None
            ):
                return SpeechPlaybackResponse(
                    status="denied", reason_code="guest_not_allowed"
                )
            ticket = self._tickets.pop(speech_id, None)
            if ticket is None or ticket.expires < time.monotonic():
                return SpeechPlaybackResponse(
                    status="denied", reason_code="speech_session_invalid"
                )
            status = self.status(ticket.language, ticket.override)
            if status.state != "SAM_VOICE_READY":
                return SpeechPlaybackResponse(
                    status="denied", reason_code=status.reason_code
                )
            if (status.provider, status.profile) != (ticket.provider, ticket.profile):
                return SpeechPlaybackResponse(
                    status="denied", reason_code="speech_profile_changed"
                )
            try:
                validate_text(ticket.text)  # privacy is re-evaluated per response
            except Exception:
                return SpeechPlaybackResponse(
                    status="denied", reason_code="speech_content_withheld"
                )
            privacy = PrivacyPolicy().classify((ticket.text,), declared=ticket.privacy)
            if ticket.external and privacy >= PrivacyClass.PRIVATE:
                return SpeechPlaybackResponse(
                    status="denied", reason_code="private_speech_withheld"
                )
            key = (ticket.provider, ticket.profile)
            scope = PermissionScope(segments=("assistant", *key))
            if key not in self._grants:
                grant_id = "sam-speech-" + uuid4().hex
                now = self.runtime.clock()
                self.runtime.grants.create_grant(
                    PermissionGrant(
                        grant_id=grant_id,
                        principal=self.runtime.principal,
                        resource=PermissionResource.SPEECH_SYNTHESIS,
                        action=PermissionAction.SEND,
                        scope=scope,
                        created_at=now,
                        updated_at=now,
                        metadata={"origin": "owner_speech_mode"},
                    )
                )
                self._grants[key] = grant_id
            if not ticket.external:
                # On-device voices (macOS and neural): PermissionEngine decides.
                decision = self.runtime.permissions.evaluate(
                    PermissionRequest(
                        principal=self.runtime.principal,
                        resource=PermissionResource.SPEECH_SYNTHESIS,
                        action=PermissionAction.SEND,
                        scope=scope,
                        target="Sam voice output",
                        correlation_id=speech_id,
                    )
                )
                if decision.outcome.value != "allow":
                    return SpeechPlaybackResponse(
                        status="denied", reason_code="speech_permission_denied"
                    )
                if ticket.kind != "neural":
                    self.runtime.activity.add(
                        "speech", "Sam speech authorized", "local"
                    )
                    return SpeechPlaybackResponse(
                        status="ok",
                        kind="local",
                        text=ticket.text,
                        language=ticket.language,
                        rate=self.local_rate(),
                    )
            gateway = self.runtime.automatic_speech_gateway
            if ticket.kind != "neural" and gateway is None:
                return SpeechPlaybackResponse(
                    status="failed", reason_code="speech_provider_unavailable"
                )
        if ticket.kind == "neural":
            return self._play_neural(ticket, speech_id, generation)
        assert gateway is not None
        # The owner can turn speech off while an external request is running.
        # PermissionEngine still re-evaluates immediately before dispatch.
        result = gateway.synthesize(
            SynthesisRequest(
                principal=self.runtime.principal,
                text=ticket.text,
                trusted_voice_profile=ticket.profile,
                request_id=speech_id,
                speed=self.speed(),
            )
        )
        with self._lock:
            if (
                generation != self._generation
                or not self.runtime.owner_settings.voice_responses()
            ):
                return SpeechPlaybackResponse(
                    status="denied", reason_code="automatic_speech_off"
                )
            if result.status is not TTSStatus.SUCCEEDED or result.audio is None:
                reason = (
                    result.error_category.value
                    if result.error_category
                    else "speech_provider_unavailable"
                )
                # Never go silent: the premium voice failed (network, credits,
                # key), so the same authorized text is spoken by the LOCAL
                # voice instead — local is strictly more private.
                local = self._local_voice_fallback(ticket, speech_id)
                if local is not None:
                    return local
                return SpeechPlaybackResponse(status="failed", reason_code=reason)
            return SpeechPlaybackResponse(
                status="ok",
                kind="audio",
                language=ticket.language,
                audio_base64=base64.b64encode(result.audio.audio_bytes).decode("ascii"),
                audio_format=result.audio.format.value,
                byte_length=result.audio.byte_length,
            )
