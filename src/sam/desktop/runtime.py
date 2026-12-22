"""The desktop composition root.

Builds the existing engines once, in-process, with **no new policy**:

* the local principal is a constant of the trusted backend (``local-user``);
  no request can carry or change it;
* a small, documented set of *bootstrap grants* is created here, by trusted
  code, for that principal (see ``bootstrap_grants``). They are ordinary
  ``PermissionGrant`` rows that the Permissions view shows and the user may
  revoke — the UI can never create one;
* MCP is composed as an empty registry whose **administrative** handle is
  discarded after construction; only the read-only reader is kept, so nothing
  reachable from this runtime can register, enable, or replace a tool;
* voice input and speech output are only "configured" if a real provider was
  injected/configured. No fake provider is ever silently used in production.

Nothing here writes to Memory or Knowledge on its own.
"""

from __future__ import annotations

import contextlib
import hmac
import re
import threading
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from threading import RLock
from typing import Any, cast

from sam.agent.core import AgentCore
from sam.apps.service import AppControl
from sam.career.attempts import AttemptStore, ExternalAction
from sam.career.audit import InMemoryCareerAuditSink
from sam.career.readiness import ExternalActionReadiness
from sam.career.repository import CareerRepository, InMemoryCareerRepository
from sam.career.service import CareerService
from sam.core.config import Settings
from sam.desktop.career_ports import KnowledgePapers, ProfessionalEvidence
from sam.desktop.conversation import VoiceConversationStore
from sam.desktop.identity import DesktopVoiceIdentity
from sam.imagegen.service import ImageService
from sam.knowledge.audit import InMemoryKnowledgeAuditSink
from sam.knowledge.engine import KnowledgeEngine
from sam.knowledge.hybrid_index import HybridKnowledgeIndex, SQLiteVectorStore
from sam.knowledge.store import (
    InMemoryKnowledgeStore,
    KnowledgeStore,
    OriginalFileStore,
)
from sam.language.hint import HintedTranscriptionProvider
from sam.language.lock import LanguageLock
from sam.language.policy import LanguagePolicy, LanguagePreference
from sam.local_ai.runtime import LocalAIRuntime
from sam.mcp.registry import MCPRegistryAdmin, MCPRegistryReader
from sam.memory.engine import MemoryEngine
from sam.memory.store import InMemoryMemoryStore, MemoryStore
from sam.memory.working import InMemoryWorkingMemoryStore
from sam.models.factory import ModelSettingsStore
from sam.models.models import PrivacyClass
from sam.models.router import ModelRouter
from sam.permissions.audit import InMemoryAuditSink
from sam.permissions.confirmation import InMemoryConfirmationProvider
from sam.permissions.engine import PermissionEngine
from sam.permissions.models import (
    GrantStatus,
    PermissionAction,
    PermissionGrant,
    PermissionResource,
    PermissionScope,
    Principal,
    PrincipalKind,
    utc_now,
)
from sam.permissions.store import InMemoryPermissionStore
from sam.proactive.audit import InMemoryProactiveAuditSink
from sam.proactive.conditions import (
    ConditionEntry,
    ConditionRegistry,
    RequiredPermission,
)
from sam.proactive.observers import (
    CountObserver,
    deadline_entry,
    professional_conflicts_entry,
    provider_status_entry,
)
from sam.proactive.repository import (
    InMemoryProactiveRepository,
    ProactiveRepository,
)
from sam.proactive.service import ProactiveService
from sam.professional.audit import InMemoryProfessionalAuditSink
from sam.professional.candidates import RouterCandidateExtractor
from sam.professional.identity import OwnerProfessionalIdentity
from sam.professional.repository import (
    InMemoryProfessionalRepository,
    ProfessionalRepository,
)
from sam.professional.service import ProfessionalService
from sam.storage.audit import (
    DurableCareerAuditSink,
    DurablePermissionAuditSink,
)
from sam.storage.career import SQLiteCareerRepository
from sam.storage.knowledge import SQLiteKnowledgeStore, rebuild_index
from sam.storage.memory import SQLiteMemoryStore
from sam.storage.migrations import CURRENT_VERSION
from sam.storage.proactive import SQLiteProactiveRepository
from sam.storage.professional import SQLiteProfessionalRepository
from sam.storage.settings import InMemoryOwnerSettings, OwnerSettingsStore
from sam.system.secrets import CredentialReport
from sam.system.startup import DurableState, StartupPhase, StartupReport
from sam.tts.agent_boundary import TTSAgentBoundary
from sam.tts.audit import InMemoryTTSAuditSink
from sam.tts.credentials import (
    TTSCredentialReference,
    credentials_from_settings,
    gemini_credentials_from_settings,
    openrouter_credentials_from_settings,
)
from sam.tts.fish_audio import FISH_ALLOWED_MODELS, FISH_PROVIDER_ID, FishAudioProvider
from sam.tts.gateway import TTSGateway
from sam.tts.gemini_tts import GEMINI_PROVIDER_ID, GEMINI_TTS_MODEL, GeminiTTSProvider
from sam.tts.models import TrustedVoiceProfile, TTSAudioFormat
from sam.tts.openrouter import (
    OPENROUTER_TTS_PROVIDER_ID,
    OpenRouterTTSProvider,
    openrouter_speech_languages,
)
from sam.tts.profiles import TrustedVoiceProfiles
from sam.tts.provider import SpeechSynthesisProvider
from sam.voice.agent_boundary import AgentSink, VoiceAgentBoundary
from sam.voice.audit import InMemoryVoiceAuditSink
from sam.voice.gateway import VoiceGateway
from sam.voice.models import MAX_VOICE_PROVIDER_TIMEOUT_SECONDS, StartSessionRequest
from sam.voice.transcription import TranscriptionProvider
from sam.voice.wake import WakeRateLimiter
from sam.voice_identity.providers import SpeakerEmbeddingProvider
from sam.voice_identity.store import VoiceProfileStore
from sam.voice_local.install import VoiceModelInstaller, required_models
from sam.voice_local.neural_tts import TinyAvaEngine

LOCAL_PRINCIPAL = Principal(kind=PrincipalKind.USER, id="local-user")
KNOWLEDGE_COLLECTION = "default"
DEFAULT_SPEECH_PROFILE = "sam_default"
MAX_ACTIVITY_ENTRIES = 200
MAX_STEP_UP_ATTEMPTS = 3


@dataclass(frozen=True)
class ActivityRecord:
    timestamp: datetime
    kind: str
    label: str
    outcome: str


class ActivityLog:
    """A bounded, in-memory, content-free log of what the desktop did this
    session. It stores labels and outcomes only — never message text."""

    def __init__(self) -> None:
        self._items: deque[ActivityRecord] = deque(maxlen=MAX_ACTIVITY_ENTRIES)
        self._lock = RLock()

    def add(self, kind: str, label: str, outcome: str) -> None:
        with self._lock:
            self._items.append(ActivityRecord(utc_now(), kind, label, outcome))

    def items(self) -> tuple[ActivityRecord, ...]:
        with self._lock:
            return tuple(self._items)


class DesktopRuntime:
    """Holds the composed engines. Attributes are the *runtime* surface: note
    that no ``MCPRegistryAdmin`` and no credential provider is stored here."""

    def __init__(
        self,
        *,
        settings: Settings,
        agent: AgentCore,
        agent_configured: bool,
        model_router: ModelRouter | None = None,
        model_settings: ModelSettingsStore | None = None,
        mcp_registry: MCPRegistryReader,
        transcription_provider: TranscriptionProvider | None,
        speech_provider: SpeechSynthesisProvider | None,
        speech_profiles: TrustedVoiceProfiles | None,
        extra_speech_providers: Sequence[SpeechSynthesisProvider] = (),
        speaker_embedder: SpeakerEmbeddingProvider | None = None,
        profile_store: VoiceProfileStore | None = None,
        clock: Callable[[], datetime] = utc_now,
        durable: DurableState | None = None,
        startup: StartupReport | None = None,
        credentials: CredentialReport | None = None,
        voice_readiness: str = "disabled",
        voice_installer: VoiceModelInstaller | None = None,
        step_up_writer: Callable[[str], None] | None = None,
        neural_voice: TinyAvaEngine | None = None,
    ) -> None:
        self.settings = settings
        # Phase 17: durable state (None = in-memory development / tests) and
        # the startup report. A BLOCKED startup serves only its status.
        self.durable = durable
        self.startup = startup or StartupReport()
        self.credentials = credentials
        # In-app owner setup: why local voice is (un)available, the
        # owner-started model installer, and a WRITE-ONLY capability that can
        # store exactly one credential (the step-up secret) in the Keychain,
        # once. This is still not a credential provider: nothing reachable
        # from the runtime can read, list or change any other credential.
        self.voice_readiness = voice_readiness
        self.voice_installer = voice_installer
        self._step_up_writer = step_up_writer
        from sam.desktop.voice_mode import owner_settings_for

        self.voice_identity_mode = settings.voice_identity_mode
        self.owner_settings: OwnerSettingsStore = owner_settings_for(
            settings.voice_identity_mode,
            durable.owner_settings if durable is not None else InMemoryOwnerSettings(),
        )
        self.principal = LOCAL_PRINCIPAL
        self.agent = agent
        self._agent_configured = agent_configured
        self.model_router = model_router
        # Sam-managed on-device AI runtime (desktop app only; never in tests
        # unless a composition supplies one).
        self.local_ai: LocalAIRuntime | None = (
            LocalAIRuntime() if settings.local_ai_enabled else None
        )
        # Local Creative Mode: on-device image generation (desktop app only).
        self.images: ImageService | None = None
        if settings.local_ai_enabled and durable is not None:
            self.images = ImageService(
                durable.data_dir / "media" / "images",
                settings=self.owner_settings.choice,
                set_setting=self.owner_settings.set_choice,
                record=lambda kind, label, outcome: self.activity.add(
                    kind, label, outcome
                ),
            )
        self.model_settings = model_settings
        self.mcp_registry = mcp_registry
        self.clock = clock

        self.grants = InMemoryPermissionStore()
        self.confirmations = InMemoryConfirmationProvider()
        self.permission_audit = (
            DurablePermissionAuditSink(durable.audit)
            if durable is not None
            else InMemoryAuditSink()
        )
        self.permissions = PermissionEngine(
            store=self.grants,
            confirmation_provider=self.confirmations,
            audit_sink=self.permission_audit,
            clock=clock,
        )

        # Phase 17: durable repositories load here (REPOSITORY_INIT). A persisted
        # record that fails validation BLOCKS startup (fail closed); there is
        # never a silent fallback to empty state for durable data.
        repos = _repositories(durable, self.startup)
        # Knowledge Library index: hybrid BM25 + LOCAL semantic vectors when
        # the verified embedding model is installed (never a network service),
        # keyword-only otherwise. Vectors persist next to the chunks.
        embedder = None
        if settings.knowledge_embeddings == "auto":
            from sam.knowledge.embeddings_local import LocalE5Embedder

            embedder = LocalE5Embedder()
        vector_store = (
            SQLiteVectorStore(durable.db)
            if durable is not None and isinstance(repos.knowledge, SQLiteKnowledgeStore)
            else None
        )
        knowledge_index = HybridKnowledgeIndex(embedder, vector_store)
        self.knowledge_index = knowledge_index
        self.knowledge_scope: tuple[str, ...] | None = None
        from sam.desktop.voice_stream import VoiceStreams

        self.voice_streams = VoiceStreams(self)
        self.knowledge_vectors = vector_store
        if isinstance(repos.knowledge, SQLiteKnowledgeStore):
            rebuild_index(repos.knowledge, knowledge_index)
        self.knowledge = KnowledgeEngine(
            store=repos.knowledge,
            index=knowledge_index,
            permission_engine=self.permissions,
            audit_sink=InMemoryKnowledgeAuditSink(),
            clock=clock,
            originals=_knowledge_originals(durable, repos.knowledge),
        )
        # Nothing outlives its document: drop files of documents deleted
        # while a previous run was interrupted.
        self.knowledge.sweep_originals()
        # Professional Intelligence (Phase 14): a SEPARATE domain from Memory and
        # Knowledge. In-memory only; model candidate extraction (optional, untrusted)
        # goes through the Phase 13 router, so its privacy and cost policy apply.
        self.professional_audit = InMemoryProfessionalAuditSink()
        self.professional = ProfessionalService(
            repository=repos.professional,
            permission_engine=self.permissions,
            audit_sink=self.professional_audit,
            candidate_extractor=(
                RouterCandidateExtractor(model_router)
                if model_router is not None
                else None
            ),
            owner_identity=_owner_identity(settings),
            clock=clock,
        )
        # Career & PhD Agent (Phase 16): review-first. Reads Professional evidence
        # and Knowledge papers through read-only ports; drafts stay local. No
        # submission adapter and no e-mail tool are configured, so nothing can be
        # submitted or sent from this runtime (fail closed).
        self.career_audit = (
            DurableCareerAuditSink(durable.audit)
            if durable is not None
            else InMemoryCareerAuditSink()
        )
        self.career = CareerService(
            permission_engine=self.permissions,
            evidence=ProfessionalEvidence(self.professional),
            papers=KnowledgePapers(self.knowledge, KNOWLEDGE_COLLECTION),
            repository=repos.career,
            audit_sink=self.career_audit,
            clock=clock,
            attempt_store=repos.attempts,
            readiness=self._career_readiness,
        )
        # Proactive Agent (Phase 15): owner-defined reminders, summaries and
        # condition watches. In-memory only. Every run is authorized by the
        # PermissionEngine at run time; summaries go through the Phase 13 router;
        # observers only READ, each under its own permission. The scheduler thread
        # is started by the application lifespan, never here.
        self.proactive_audit = InMemoryProactiveAuditSink()
        self.proactive = ProactiveService(
            permission_engine=self.permissions,
            repository=repos.proactive,
            registry=_proactive_registry(self),
            router=model_router,
            audit_sink=self.proactive_audit,
            clock=clock,
        )
        self.memory = MemoryEngine(
            store=repos.memory,
            working_store=InMemoryWorkingMemoryStore(),
        )
        self._compose_life_memory(durable, repos.memory, clock)
        self.activity = ActivityLog()
        self._step_up_failures: dict[str, tuple[int, datetime]] = {}
        self.language = LanguagePolicy(
            lock=LanguageLock(
                allow_temporary=lambda: (
                    self.owner_settings.choice("language.allow_temporary") != "off"
                )
            ),
            owner_default=lambda: self.owner_settings.choice("language.default"),
        )
        self._step_up_lock = RLock()

        self.voice_boundary: VoiceAgentBoundary | None = None
        self.voice_gateway: VoiceGateway | None = None
        # Hands-free wake word: ONLY a local recognizer (set by create_runtime
        # from the local voice stack, or by a trusted test composition). Never
        # a cloud STT provider. Room audio is bounded by the rate limiter.
        self.wake_transcriber: TranscriptionProvider | None = None
        self.wake_limiter = WakeRateLimiter()
        self._voice_session: str | None = None
        self.voice_conversations = VoiceConversationStore(clock=clock)
        self._voice_lock = RLock()
        self._voice_warmup_thread: threading.Thread | None = None
        if transcription_provider is not None:
            self.voice_gateway = VoiceGateway(
                permission_engine=self.permissions,
                transcription_provider=transcription_provider,
                audit_sink=InMemoryVoiceAuditSink(),
                clock=clock,
                provider_timeout_seconds=MAX_VOICE_PROVIDER_TIMEOUT_SECONDS,
            )
            self.voice_boundary = VoiceAgentBoundary(self.voice_gateway, agent)

        # Owner voice identity is composed only when an embedder, a secure
        # profile store AND a transcription provider are all configured.
        self.speech_profile_languages: dict[str, frozenset[str]] = {}
        self.identity: DesktopVoiceIdentity | None = None
        if (
            speaker_embedder is not None
            and profile_store is not None
            and transcription_provider is not None
        ):
            self.identity = DesktopVoiceIdentity(
                embedder=speaker_embedder,
                store=profile_store,
                transcriber=transcription_provider,
                agent=agent,
                threshold=settings.speaker_verification_threshold,
                language=self.language,
                clock=clock,
            )

        self.speech_profiles = speech_profiles
        self.speech_boundary: TTSAgentBoundary | None = None
        self.automatic_speech_gateway: TTSGateway | None = None
        self.speech_provider_id: str | None = None
        if speech_provider is not None and speech_profiles is not None:
            gateway = TTSGateway(
                permission_engine=self.permissions,
                provider=speech_provider,
                extra_providers=extra_speech_providers,
                profiles=speech_profiles,
                audit_sink=InMemoryTTSAuditSink(),
                clock=clock,
            )
            self.speech_boundary = TTSAgentBoundary(gateway)
            self.automatic_speech_gateway = TTSGateway(
                permission_engine=self.permissions,
                provider=speech_provider,
                extra_providers=extra_speech_providers,
                profiles=speech_profiles,
                audit_sink=InMemoryTTSAuditSink(),
                clock=clock,
                assistant_mode=True,
            )
            self.speech_provider_id = speech_provider.provider_id
            for profile in speech_profiles.list_profiles():
                # Language support belongs to the configured provider model,
                # independently of owner enrollment and profile display name.
                if profile.provider_id == OPENROUTER_TTS_PROVIDER_ID:
                    languages = openrouter_speech_languages(profile.provider_model)
                elif profile.provider_id == GEMINI_PROVIDER_ID:
                    languages = frozenset({"fa"})
                elif profile.provider_id == "elevenlabs":
                    from sam.tts.elevenlabs import elevenlabs_languages

                    languages = elevenlabs_languages(profile.provider_model)
                elif profile.provider_id == "azure-speech":
                    from sam.tts.azure import AZURE_VOICES

                    tag = AZURE_VOICES.get(profile.provider_voice_reference, "")
                    languages = frozenset({tag.split("-")[0]} - {""})
                else:
                    languages = frozenset({"en"})
                self.speech_profile_languages[profile.profile_id] = languages

        # On-device neural voice (Persian Mana / English Maya). Loaded lazily;
        # available only once the owner installed the verified model.
        self.neural_voice: TinyAvaEngine | None = neural_voice
        if neural_voice is None and settings.local_neural_voice == "auto":
            self.neural_voice = TinyAvaEngine()
        from sam.desktop.speech import SamSpeechService

        self.sam_speech = SamSpeechService(self)

        if durable is not None and not self.startup.blocked:
            # Crash recovery for Career items (their attempts were recovered at
            # the RECOVERY phase): nothing that was in flight becomes retryable.
            self.startup.recovery.update(self.career.recover_after_restart())
        self.startup.done(StartupPhase.REPOSITORY_INIT)
        self.self_improvement_repo: str | None = _dev_repository(
            settings.self_improvement_repo
        )
        bootstrap_grants(self)
        self.app_control: AppControl | None = None
        if settings.app_control_enabled:
            self._compose_app_control()
        self.research: Any = None
        if settings.web_research_enabled:
            self._compose_research()
        self.improvement_worker: Any = None
        if self.self_improvement_repo:
            self._compose_improvement_worker(self.self_improvement_repo)
        self.startup.done(StartupPhase.SECURITY_BOUNDARY_INIT)

    def _compose_research(self) -> None:
        """Live web research through Sam-owned, bounded web tools. Each page
        domain is a PermissionEngine decision (BROWSER READ, ``web/<site>``);
        the model never gets network access."""

        from sam.permissions.models import DecisionOutcome, PermissionRequest
        from sam.research.engine import ResearchEngine
        from sam.research.web import WebClient

        def authorize(site: str) -> bool:
            try:
                request = PermissionRequest(
                    principal=self.principal,
                    action=PermissionAction.READ,
                    resource=PermissionResource.BROWSER,
                    scope=PermissionScope.from_path(f"web/{site}"),
                    reason="Web research",
                    target=site,
                )
            except Exception:
                return False
            return self.permissions.evaluate(request).outcome is DecisionOutcome.ALLOW

        self.research = ResearchEngine(WebClient(), authorize, clock=self.clock)
        cdi = getattr(self, "app_commands", None)
        registry = getattr(cdi, "registry", None)
        if registry is not None:
            from sam.cdi.registry import CapabilityStatus

            def status() -> CapabilityStatus:
                reason = research_unavailable(self)
                return CapabilityStatus("web.research", reason is None, reason)

            registry.register("web.research", status)

    def _compose_improvement_worker(self, root: str) -> None:
        """Sam's own bounded code-improvement loop (development builds)."""

        from sam.agent.models import AgentRequest
        from sam.coding.executor import CodingExecutor
        from sam.coding.models import RepositoryContext
        from sam.coding.repository import RepositoryBackend, SubprocessCommandRunner
        from sam.improvement.worker import ImprovementWorker

        backend = RepositoryBackend(
            context=RepositoryContext(
                repository_id=SELF_IMPROVEMENT_REPOSITORY_ID,
                root=root,
                allowed_paths=("src", "docs"),
            ),
            command_runner=SubprocessCommandRunner(),
        )
        executor = CodingExecutor(
            repository=backend, permission_engine=self.permissions, clock=self.clock
        )

        def propose(prompt: str) -> str:
            # The model only SUGGESTS (trusted code validates); the plain
            # agent, never the app-control wrapper.
            agent = getattr(self.agent, "inner", self.agent)
            response = agent.execute(
                AgentRequest(message=prompt), "self-improvement", response_language="en"
            )
            return str(response.message or "")

        def research(goal: str) -> str | None:
            from sam.research.engine import context_block

            if self.research is None or research_unavailable(self) is not None:
                return None
            if not re.search(r"research|web|search|internet|source", goal, re.I):
                return None
            found = self.research.research(f"best practices {goal}")
            return context_block(found) if found.ok else None

        self.improvement_worker = ImprovementWorker(
            executor,
            self.improvement,
            propose,
            self.principal,
            clock=self.clock,
            research=research,
        )

    def _compose_life_memory(
        self, durable: Any, legacy: MemoryStore, clock: Callable[[], datetime]
    ) -> None:
        """Personal Life Memory, Engineering Lessons and the
        SelfImprovementEngine: Sam-owned, local SQLite (the app database, so
        backups include them), the same for every model provider."""

        from sam.improvement.commands import ImprovementCommands
        from sam.improvement.engine import SelfImprovementEngine, seed_lessons
        from sam.lifememory.commands import MemoryCommands
        from sam.lifememory.context import PersonalizationContextBuilder
        from sam.lifememory.engine import LifeMemoryEngine
        from sam.lifememory.store import LifeMemoryStore
        from sam.storage.database import Database
        from sam.storage.migrations import migrate

        if durable is not None:
            db = durable.db
        else:
            db = Database(":memory:")
            migrate(db)
        choice = self.owner_settings.choice
        self.life_memory = LifeMemoryEngine(
            LifeMemoryStore(db),
            reflection_enabled=lambda: choice("memory.personal_reflection") == "on",
            clock=clock,
        )
        temporary = lambda: choice("memory.temporary") == "on"  # noqa: E731
        self.personalizer = PersonalizationContextBuilder(
            self.life_memory,
            temporary=temporary,
            temporary_uses_memory=lambda: (
                choice("memory.temporary_uses_memory") != "off"
            ),
        )
        self.memory_commands = MemoryCommands(
            self.life_memory,
            temporary=temporary,
            set_temporary=lambda on: self.owner_settings.set_choice(
                "memory.temporary", "on" if on else "off"
            ),
        )
        self.improvement = SelfImprovementEngine(db, clock=clock)
        seed_lessons(self.improvement)
        from sam.desktop.capabilities import capability_catalog

        self.capabilities = capability_catalog(self)
        self.improvement_commands = ImprovementCommands(
            self.improvement, self.capabilities
        )
        _import_legacy_memories(self.life_memory, legacy)
        self.life_memory.consolidate()
        # Conversation continuity: persistent threads + checkpoints, so a New
        # Chat, a sleep or a restart never gives the owner an empty Sam.
        from sam.continuity.context import ContinuityContextBuilder
        from sam.continuity.store import ConversationStore

        self.conversations = ConversationStore(db, clock=clock)
        self.continuity = ContinuityContextBuilder(
            self.conversations,
            setting=choice,
            personalizer=self.personalizer,
            clock=clock,
        )

    def _compose_app_control(self) -> None:
        """Owner-approved app control: APPLICATION grants come only from the
        owner's per-app decisions; app commands are intercepted before any
        model and decided by the PermissionEngine."""

        from sam.apps.access import InMemoryAppAccessStore, SQLiteAppAccessStore
        from sam.apps.agent import AppCommandAgent
        from sam.apps.catalog import AppCatalog
        from sam.apps.commands import AppCommandRouter
        from sam.apps.launcher import MacLauncher
        from sam.models.models import ProviderId
        from sam.models.providers.ollama import OllamaLocalProvider

        store = (
            SQLiteAppAccessStore(self.durable.db)
            if self.durable is not None
            else InMemoryAppAccessStore()
        )
        self.app_control = AppControl(
            engine=self.permissions,
            grants=self.grants,
            store=store,
            catalog=AppCatalog(),
            launcher=MacLauncher(),
            principal=self.principal,
            clock=self.clock,
        )
        self.app_control.sync_grants()
        local = (
            self.model_router.provider_object(ProviderId.OLLAMA_LOCAL)
            if self.model_router is not None
            else None
        )
        proposer = (
            local.propose_app_action if isinstance(local, OllamaLocalProvider) else None
        )
        from sam.cdi.mac import MacInput, available
        from sam.cdi.router import CdiRouter
        from sam.cdi.spotify import SpotifyDesktop
        from sam.cdi.vision import OllamaLocator

        on_mac = available()
        cdi = CdiRouter(
            AppCommandRouter(self.app_control, proposer),
            spotify=SpotifyDesktop() if on_mac else None,
            input_backend=MacInput() if on_mac else None,
            # Screen understanding is ON-DEVICE only (local vision model).
            locator=(
                OllamaLocator(local.tool_model)
                if isinstance(local, OllamaLocalProvider)
                else None
            ),
            settings=self.owner_settings.choice,
            images=self.images,
            # Recurring control failures -> self-improvement signals (the
            # engine only records proposals; it never changes policy).
            signal=lambda kind, area, key, title: (
                self.improvement.record_signal(kind, area, key, title)
                if getattr(self, "improvement", None) is not None
                else None
            ),
        )
        cdi.sync_grants()
        self.app_control.listeners.append(cdi.sync_grants)
        self.app_commands = cdi
        # Same execute() contract as AgentCore (duck-typed agent sink).
        self.agent = cast(
            "AgentCore",
            AppCommandAgent(self.agent, cdi, self.activity.add, note=cdi.manifest),
        )

    # ---------------------------------------------------------- phase 17

    @property
    def agent_configured(self) -> bool:
        """Provider readiness can change after startup (for example a login)."""
        if self.model_router is not None:
            return self.model_router.any_usable()
        return self._agent_configured

    @agent_configured.setter
    def agent_configured(self, configured: bool) -> None:
        self._agent_configured = configured

    @property
    def blocked_reason(self) -> str | None:
        return self.startup.reason_code if self.startup.blocked else None

    def _career_readiness(
        self, action: ExternalAction, adapter_configured: bool
    ) -> ExternalActionReadiness:
        """Real SUBMIT / SEND readiness, from facts only this runtime knows.
        Phase 17 configures no adapter, so this is never fully ready."""

        durable = self.durable is not None and not self.startup.blocked
        resource_action = (
            PermissionAction.SUBMIT
            if action is ExternalAction.SUBMIT
            else PermissionAction.SEND
        )
        granted = any(
            g.status is GrantStatus.ACTIVE
            for g in self.grants.list_grants(
                self.principal,
                resource=PermissionResource.CAREER,
                action=resource_action,
            )
        )
        return ExternalActionReadiness(
            durable_store_ready=durable and self.career.attempts.durable,
            migrations_ready=durable and self.startup.schema_version == CURRENT_VERSION,
            idempotency_ready=durable and self.career.attempts.durable,
            # a trusted adapter must also support read-only reconciliation;
            # none is configured in this build
            reconciliation_ready=False,
            destination_validation_ready=True,
            adapter_configured=adapter_configured,
            permission_ready=granted,
        )

    # ------------------------------------------------------------ step-up

    def check_step_up(
        self,
        key: str,
        supplied: str | None,
        *,
        cooldown: timedelta | None = None,
    ) -> str:
        """Verify the step-up secret (the Phase 11 authentication boundary).

        Returns ``"ok"``, ``"unavailable"`` (no secret configured: the action
        cannot be approved from the desktop), ``"failed"`` or ``"locked"``.
        A confirmation id is locked for good after too many wrong attempts;
        a reusable action key (``cooldown`` given) unlocks after the cooldown.
        """

        secret = self.settings.desktop_step_up_secret
        if secret is None:
            return "unavailable"
        now = self.clock()
        with self._step_up_lock:
            count, last = self._step_up_failures.get(key, (0, now))
            if count >= MAX_STEP_UP_ATTEMPTS:
                if cooldown is not None and now - last >= cooldown:
                    count = 0
                else:
                    return "locked"
            expected = secret.get_secret_value().encode("utf-8")
            given = (supplied or "").encode("utf-8")
            if supplied and hmac.compare_digest(given, expected):
                self._step_up_failures.pop(key, None)
                return "ok"
            count += 1
            self._step_up_failures[key] = (count, now)
            return "locked" if count >= MAX_STEP_UP_ATTEMPTS else "failed"

    def step_up_configured(self) -> bool:
        return self.settings.desktop_step_up_secret is not None

    def configure_step_up(self, value: str) -> str:
        """First-time owner setup of the step-up secret, from the app.

        Allowed only while NO step-up secret exists (replacing one requires the
        admin CLI, i.e. local terminal access, exactly as before). The value is
        stored through the Keychain boundary and then held only in these
        in-memory settings, like a secret resolved at startup. It is never
        logged, audited, persisted elsewhere or returned. Returns ``ok`` |
        ``already_set`` | ``unavailable`` | ``too_short`` | ``store_error``.
        """

        from pydantic import SecretStr

        from sam.system.secrets import MIN_STEP_UP_CHARS, SecretUnavailable

        with self._step_up_lock:
            if self.settings.desktop_step_up_secret is not None:
                return "already_set"
            if self._step_up_writer is None:
                return "unavailable"
            if len(value) < MIN_STEP_UP_CHARS or not value.strip():
                return "too_short"
            try:
                self._step_up_writer(value)
            except SecretUnavailable:
                return "store_error"
            self.settings = self.settings.model_copy(
                update={"desktop_step_up_secret": SecretStr(value)}
            )
            return "ok"

    def warm_wake_recognizer(self) -> None:
        """Warm local recognition and speaker weights; never audio or profiles."""

        providers = (
            self.wake_transcriber,
            self.identity.embedder if self.identity is not None else None,
        )

        def warm() -> None:
            # Sequential loading limits startup contention on a small desktop.
            # A failure remains a normal fail-closed request-time error.
            for provider in providers:
                with contextlib.suppress(Exception):
                    preload = getattr(provider, "preload", None)
                    if callable(preload):
                        preload()

        with self._voice_lock:
            if (
                self._voice_warmup_thread is not None
                and self._voice_warmup_thread.is_alive()
            ):
                return
            self._voice_warmup_thread = threading.Thread(
                target=warm, name="sam-voice-warmup", daemon=True
            )
            self._voice_warmup_thread.start()

    def voice_boundary_for(
        self, preference: LanguagePreference, *, agent: AgentSink | None = None
    ) -> VoiceAgentBoundary | None:
        """A per-request owner voice boundary that applies the language policy."""

        if self.voice_gateway is None:
            return None

        def language_for(text: str, tag: str | None) -> str:
            decision = self.language.resolve(preference, text, stt_language=tag)
            return decision.response_language

        return VoiceAgentBoundary(
            self.voice_gateway,
            self.agent if agent is None else agent,
            language_for=language_for,
        )

    # -------------------------------------------------------------- voice

    def voice_session(self) -> str | None:
        """The single, server-managed voice session. Opened lazily through the
        gateway (so it is permission-checked), never by a request."""

        if self.voice_gateway is None:
            return None
        with self._voice_lock:
            if self._voice_session is None:
                result = self.voice_gateway.start_session(
                    StartSessionRequest(principal=self.principal)
                )
                self._voice_session = result.session_id
            return self._voice_session

    def reset_voice_session(self) -> None:
        with self._voice_lock:
            self._voice_session = None

    @property
    def speech_profile_ids(self) -> list[str]:
        if self.speech_boundary is None or self.speech_profiles is None:
            return []
        return [p.profile_id for p in self.speech_profiles.list_profiles() if p.enabled]


@dataclass(frozen=True)
class _Repositories:
    memory: MemoryStore
    knowledge: KnowledgeStore
    professional: ProfessionalRepository
    career: CareerRepository
    proactive: ProactiveRepository
    attempts: AttemptStore | None


def _knowledge_originals(
    durable: DurableState | None, store: KnowledgeStore
) -> OriginalFileStore | None:
    """Sam-owned copies of imported documents, next to the database
    (``<data dir>/knowledge/files``), only when Knowledge itself is durable."""

    if durable is None or not isinstance(store, SQLiteKnowledgeStore):
        return None

    from sam.storage.originals import SamOriginalFiles

    return SamOriginalFiles(durable.data_dir / "knowledge" / "files")


def _repositories(
    durable: DurableState | None, startup: StartupReport
) -> _Repositories:
    """Durable repositories when storage is ready, in-memory otherwise.

    Short-term working memory, confirmations and step-up state are never
    among them: they are intentionally ephemeral."""

    if durable is not None and not startup.blocked:
        db = durable.db
        try:
            return _Repositories(
                memory=SQLiteMemoryStore(db),
                knowledge=SQLiteKnowledgeStore(db),
                professional=SQLiteProfessionalRepository(db),
                career=SQLiteCareerRepository(db),
                proactive=SQLiteProactiveRepository(db),
                attempts=durable.attempt_store,
            )
        except Exception:
            # Reason code only: never the record, the path or the error text.
            startup.fail(StartupPhase.REPOSITORY_INIT, "repository_load_failed")
    return _Repositories(
        memory=InMemoryMemoryStore(),
        knowledge=InMemoryKnowledgeStore(),
        professional=InMemoryProfessionalRepository(),
        career=InMemoryCareerRepository(),
        proactive=InMemoryProactiveRepository(),
        attempts=None,
    )


def _owner_identity(settings: Settings) -> OwnerProfessionalIdentity | None:
    """The owner's professional identity from TRUSTED local settings only.

    Invalid configuration (a one-word name or alias, too many aliases) fails
    CLOSED: no identity, so no author position is ever recorded, rather than a
    partial or loosened match."""

    try:
        return OwnerProfessionalIdentity.from_config(
            settings.owner_name, settings.owner_name_aliases
        )
    except ValueError:
        return None


def _proactive_registry(runtime: DesktopRuntime) -> ConditionRegistry:
    """The trusted conditions a watch may name. Built here, once, by Sam's code.

    Cross-domain signals are READ-only callables; the professional one goes
    through ``ProfessionalService`` (its own PROFESSIONAL/READ check) after the
    proactive runner has asked for that permission itself."""

    def open_conflicts(principal: Principal) -> int | None:
        result = runtime.professional.get_conflicts(principal)
        return len(result.data) if result.ok and result.data is not None else None

    def career_count(key: str) -> Callable[[Principal], int | None]:
        def count(principal: Principal) -> int | None:
            result = runtime.career.counts(principal)
            return result.data[key] if result.ok and result.data is not None else None

        return count

    def career_entry(condition_id: str, key: str, noun: str) -> ConditionEntry:
        # READ-only Career signals: a proactive run can notify, never submit/send.
        return ConditionEntry(
            condition_id=condition_id,
            label="career",
            permission=RequiredPermission(
                PermissionResource.CAREER,
                PermissionAction.READ,
                PermissionScope.from_path("career"),
            ),
            observer=CountObserver(career_count(key), noun),
            max_seconds=5.0,
            privacy_class=PrivacyClass.PRIVATE,
        )

    entries: list[ConditionEntry] = [
        deadline_entry(),
        professional_conflicts_entry(open_conflicts),
        career_entry("career_review_queue", "review", "career item(s)"),
        career_entry("career_deadlines", "deadlines", "application deadline(s)"),
        career_entry("career_follow_ups_due", "follow_ups", "follow-up(s)"),
    ]
    if runtime.model_router is not None:
        entries.append(provider_status_entry(runtime.model_router.provider_state))
    return ConditionRegistry.of(entries)


def bootstrap_identity(
    resource: PermissionResource, action: PermissionAction, scope: PermissionScope
) -> str:
    return f"{resource.value}:{action.value}:{scope.as_text()}"


def _dev_repository(path: str | None) -> str | None:
    """The self-improvement repository: an absolute git checkout, or None."""

    if not path:
        return None
    root = Path(path)
    if not root.is_absolute() or not (root / ".git").exists():
        return None
    if not (root / "src" / "sam").is_dir():
        return None
    return str(root.resolve())


def research_unavailable(runtime: DesktopRuntime) -> str | None:
    """Why live web research can't run right now (None: it can)."""

    choice = runtime.owner_settings.choice
    if choice("model.routing_mode") == "offline_only":
        return "offline_only"
    if choice("web.research") == "off":
        return "owner_disabled"
    return None


def bootstrap_grants(runtime: DesktopRuntime) -> None:
    """Create the trusted local defaults — the ONLY place grants are made.

    Scope is deliberately narrow: the single ``default`` Knowledge collection
    (delete still requires a confirmation by policy), the Phase 9 voice
    session operations (only if voice input is configured), speech synthesis
    for exactly the configured profile(s), the owner's Professional profile and
    the owner's own proactive tasks (``proactive``; deleting a task still
    requires a confirmation by policy). Nothing is created for
    MCP, computer control, coding, Memory writes, or any other resource, and
    nothing is wildcard/root. Each grant is tagged so the Permissions view can
    say where it came from.
    """

    now = runtime.clock()
    principal = runtime.principal
    seq = 0
    revoked = runtime.owner_settings.revoked_bootstrap_grants()

    def grant(
        resource: PermissionResource,
        action: PermissionAction,
        scope: PermissionScope,
        *,
        always_confirm: bool = False,
    ) -> None:
        nonlocal seq
        seq += 1
        # Every trusted grant is recorded (content-free) so the Activity view
        # shows exactly what authority the desktop started with and why.
        runtime.activity.add(
            "permission",
            f"Bootstrap grant: {resource.value} {action.value} {scope.as_text()}",
            "created",
        )
        runtime.grants.create_grant(
            PermissionGrant(
                grant_id=f"bootstrap-{seq:02d}",
                principal=principal,
                resource=resource,
                action=action,
                scope=scope,
                always_require_confirmation=always_confirm,
                created_at=now,
                updated_at=now,
                metadata={"origin": "desktop_bootstrap"},
            )
        )
        # An owner's revocation of a trusted default survives restarts: the
        # grant is shown, but revoked (only narrowing is ever persisted).
        if bootstrap_identity(resource, action, scope) in revoked:
            runtime.grants.revoke_grant(f"bootstrap-{seq:02d}", now=now)

    coll = KNOWLEDGE_COLLECTION
    # Live web research: reading PUBLIC web pages through Sam's own bounded
    # fetcher (MEDIUM, no confirmation by policy). Browser EXECUTE (forms,
    # logins, purchases) stays ungranted and HIGH.
    grant(
        PermissionResource.BROWSER,
        PermissionAction.READ,
        PermissionScope.from_path("web"),
    )
    grant(
        PermissionResource.KNOWLEDGE,
        PermissionAction.WRITE,
        PermissionScope.identifier(f"{coll}:ingest"),
    )
    grant(
        PermissionResource.KNOWLEDGE,
        PermissionAction.READ,
        PermissionScope.identifier(f"{coll}:list"),
    )
    grant(
        PermissionResource.KNOWLEDGE,
        PermissionAction.READ,
        PermissionScope.identifier(f"{coll}:retrieve"),
    )
    # Knowledge Library details/preview: the owner reading one of their own
    # documents (LOW). Deletion keeps its HIGH, always-confirmed policy.
    grant(
        PermissionResource.KNOWLEDGE,
        PermissionAction.READ,
        PermissionScope.from_path(coll),
    )
    grant(
        PermissionResource.KNOWLEDGE,
        PermissionAction.DELETE,
        PermissionScope.from_path(coll),
    )
    # Professional Intelligence: read, ingest and review are pre-authorized for the
    # local owner; removal is HIGH and always asks for a confirmation by policy.
    grant(
        PermissionResource.PROFESSIONAL,
        PermissionAction.READ,
        PermissionScope.identifier("profile:read"),
    )
    grant(
        PermissionResource.PROFESSIONAL,
        PermissionAction.WRITE,
        PermissionScope.identifier("profile:ingest"),
    )
    grant(
        PermissionResource.PROFESSIONAL,
        PermissionAction.UPDATE,
        PermissionScope.identifier("profile:review"),
    )
    grant(
        PermissionResource.PROFESSIONAL,
        PermissionAction.DELETE,
        PermissionScope.from_path("profile"),
    )
    # Proactive Agent: the owner may manage and run their own automations. Each
    # scheduled run is still evaluated against these grants at run time (revoking
    # EXECUTE stops them), and deleting a task always asks for a confirmation.
    for action in (
        PermissionAction.READ,
        PermissionAction.CREATE,
        PermissionAction.UPDATE,
        PermissionAction.EXECUTE,
        PermissionAction.DELETE,
    ):
        grant(
            PermissionResource.PROACTIVE,
            action,
            PermissionScope.from_path("proactive"),
        )
    # Career & PhD Agent: local, review-first work only. SUBMIT and SEND are
    # deliberately NOT bootstrapped (and no adapter exists to use them); withdrawal
    # (DELETE) is HIGH and always asks for a confirmation.
    for action in (
        PermissionAction.READ,
        PermissionAction.CREATE,
        PermissionAction.UPDATE,
        PermissionAction.DELETE,
    ):
        grant(
            PermissionResource.CAREER,
            action,
            PermissionScope.from_path("career"),
        )
    if runtime.voice_gateway is not None:
        for action in (
            PermissionAction.CREATE,
            PermissionAction.READ,
            PermissionAction.UPDATE,
        ):
            grant(
                PermissionResource.VOICE, action, PermissionScope.identifier("session")
            )
    if runtime.speech_boundary is not None and runtime.speech_profiles is not None:
        for profile in runtime.speech_profiles.list_profiles():
            if profile.enabled:
                # SEND transmits the user's text to an external provider, so
                # starting the app must not silently authorize it: every
                # synthesis asks the user first, whatever the policy table says.
                grant(
                    PermissionResource.SPEECH_SYNTHESIS,
                    PermissionAction.SEND,
                    PermissionScope(segments=(profile.provider_id, profile.profile_id)),
                    always_confirm=True,
                )
    if getattr(runtime, "self_improvement_repo", None):
        # DEVELOPMENT builds only (a repository path compiled into the dev
        # shell): Sam's bounded self-improvement loop on ITS OWN repository
        # ("sam"). Reads/search and edits are limited to src/ and docs/;
        # lint, typecheck and tests are CODE EXECUTE (HIGH: always asked) and
        # every local checkpoint commit asks too. No push, no delete.
        repo = SELF_IMPROVEMENT_REPOSITORY_ID
        R, A = PermissionResource, PermissionAction
        for area in ("src", "docs"):
            grant(R.CODE, A.READ, PermissionScope.from_path(f"{repo}/{area}"))
        for name in ("repository", "diff-check"):
            grant(R.CODE, A.READ, PermissionScope.identifier(f"{repo}:{name}"))
        for area in ("src/sam", "docs"):
            grant(R.CODE, A.WRITE, PermissionScope.from_path(f"{repo}/{area}"))
        for name in ("lint", "typecheck", "tests"):
            grant(
                R.CODE,
                A.EXECUTE,
                PermissionScope.identifier(f"{repo}:{name}"),
                always_confirm=True,
            )
        grant(
            R.GIT,
            A.CREATE,
            PermissionScope.identifier(f"{repo}:checkpoint"),
            always_confirm=True,
        )


SELF_IMPROVEMENT_REPOSITORY_ID = "sam"
PREMIUM_SPEECH_PROFILE = "sam_premium"


class AzureRegionSource:
    """The owner's Azure Speech region (closed list), read at request time."""

    def __init__(self) -> None:
        self.reader: Callable[[str], str | None] | None = None

    def __call__(self) -> str | None:
        from sam.tts.azure import AZURE_REGIONS

        if self.reader is None:
            return None
        try:
            value = self.reader("voice.azure_region")
        except Exception:
            return None
        return value if value in AZURE_REGIONS else None


AZURE_SPEECH_PROFILES = {
    "sam_azure_fa_dilara": "fa-IR-DilaraNeural",
    "sam_azure_fa_farid": "fa-IR-FaridNeural",
    "sam_azure_en_ava": "en-US-AvaNeural",
}


def azure_speech_from_settings(
    settings: Settings, region: Callable[[], str | None]
) -> tuple[SpeechSynthesisProvider, list[TrustedVoiceProfile]] | None:
    """The optional Azure voices — or ``None`` without the owner's Keychain
    key. Voices and the model come from this fixed table only."""

    from sam.tts.azure import AZURE_MODEL, AZURE_PROVIDER_ID, AzureSpeechProvider
    from sam.tts.credentials import azure_credentials_from_settings

    if settings.azure_speech_key is None:
        return None
    profiles = [
        TrustedVoiceProfile(
            profile_id=profile_id,
            provider_id=AZURE_PROVIDER_ID,
            provider_voice_reference=voice,
            provider_model=AZURE_MODEL,
        )
        for profile_id, voice in AZURE_SPEECH_PROFILES.items()
    ]
    ref = TTSCredentialReference(
        provider_id=AZURE_PROVIDER_ID, credential_id="azure-speech-main"
    )
    provider = AzureSpeechProvider(
        credentials=azure_credentials_from_settings(settings, ref),
        credential_reference=ref,
        region=region,
    )
    return provider, profiles


def elevenlabs_speech_from_settings(
    settings: Settings,
) -> tuple[SpeechSynthesisProvider, TrustedVoiceProfile] | None:
    """The optional premium voice — or ``None``. Needs the owner's Keychain
    key; the voice id and model come only from trusted local configuration."""

    from sam.tts.credentials import elevenlabs_credentials_from_settings
    from sam.tts.elevenlabs import (
        ELEVENLABS_ALLOWED_MODELS,
        ELEVENLABS_DEFAULT_VOICE,
        ELEVENLABS_PROVIDER_ID,
        ElevenLabsProvider,
        is_voice_id,
    )

    if settings.elevenlabs_api_key is None:
        return None
    voice = (settings.elevenlabs_voice_id or ELEVENLABS_DEFAULT_VOICE).strip()
    if (
        not is_voice_id(voice)
        or settings.elevenlabs_model not in ELEVENLABS_ALLOWED_MODELS
    ):
        return None
    try:
        profile = TrustedVoiceProfile(
            profile_id=PREMIUM_SPEECH_PROFILE,
            provider_id=ELEVENLABS_PROVIDER_ID,
            provider_voice_reference=voice,
            provider_model=settings.elevenlabs_model,
        )
    except ValueError:
        return None
    ref = TTSCredentialReference(
        provider_id=ELEVENLABS_PROVIDER_ID, credential_id="elevenlabs-main"
    )
    provider = ElevenLabsProvider(
        credentials=elevenlabs_credentials_from_settings(settings, ref),
        credential_reference=ref,
    )
    return provider, profile


def fish_speech_from_settings(
    settings: Settings,
) -> tuple[SpeechSynthesisProvider, TrustedVoiceProfiles] | None:
    """Build the real Fish provider + a trusted profile — or ``None``.

    Only when *both* the key and a voice reference are configured, and the
    model is on Sam's allowlist. Nothing here reads the environment: the key
    was loaded by ``Settings`` at bootstrap."""

    reference = (settings.fish_audio_voice_reference or "").strip()
    if settings.fish_audio_api_key is None or not reference:
        return None
    if settings.fish_audio_model not in FISH_ALLOWED_MODELS:
        return None
    try:
        profile = TrustedVoiceProfile(
            profile_id=DEFAULT_SPEECH_PROFILE,
            provider_id=FISH_PROVIDER_ID,
            provider_voice_reference=reference,
            provider_model=settings.fish_audio_model,
        )
    except ValueError:
        return None
    ref = TTSCredentialReference(
        provider_id=FISH_PROVIDER_ID, credential_id="fish-main"
    )
    provider = FishAudioProvider(
        credentials=credentials_from_settings(settings, ref), credential_reference=ref
    )
    return provider, TrustedVoiceProfiles([profile])


PERSIAN_SPEECH_PROFILE = "sam_persian"


def openrouter_speech_from_settings(
    settings: Settings,
) -> tuple[SpeechSynthesisProvider, TrustedVoiceProfiles] | None:
    """Use the same OpenRouter account for hosted speech and language models.

    Profiles select stock voices only; no recording or biometric data is sent.
    The existing synthesis permission/confirmation boundary still applies.
    """

    if settings.openrouter_api_key is None:
        return None
    profiles = TrustedVoiceProfiles(
        [
            TrustedVoiceProfile(
                profile_id=profile_id,
                provider_id=OPENROUTER_TTS_PROVIDER_ID,
                provider_voice_reference=settings.openrouter_tts_voice,
                provider_model=settings.openrouter_tts_model,
            )
            for profile_id in (DEFAULT_SPEECH_PROFILE, PERSIAN_SPEECH_PROFILE)
        ]
    )
    ref = TTSCredentialReference(
        provider_id=OPENROUTER_TTS_PROVIDER_ID, credential_id="openrouter-main"
    )
    provider = OpenRouterTTSProvider(
        credentials=openrouter_credentials_from_settings(settings, ref),
        credential_reference=ref,
    )
    return provider, profiles


def gemini_speech_from_settings(
    settings: Settings,
) -> tuple[SpeechSynthesisProvider, TrustedVoiceProfile] | None:
    """The OPTIONAL Persian voice: built only when ``GEMINI_API_KEY`` is
    locally configured, otherwise ``None`` (Persian stays text-only). The
    model is a Sam constant; nothing here selects a paid tier or provider."""

    if settings.gemini_api_key is None:
        return None
    try:
        profile = TrustedVoiceProfile(
            profile_id=PERSIAN_SPEECH_PROFILE,
            provider_id=GEMINI_PROVIDER_ID,
            provider_voice_reference=settings.gemini_tts_voice,
            provider_model=GEMINI_TTS_MODEL,
            output_format=TTSAudioFormat.WAV,
        )
    except ValueError:
        return None
    ref = TTSCredentialReference(
        provider_id=GEMINI_PROVIDER_ID, credential_id="gemini-main"
    )
    provider = GeminiTTSProvider(
        credentials=gemini_credentials_from_settings(settings, ref),
        credential_reference=ref,
    )
    return provider, profile


def build_desktop_runtime(
    settings: Settings,
    agent: AgentCore,
    *,
    agent_configured: bool | None = None,
    model_router: ModelRouter | None = None,
    model_settings: ModelSettingsStore | None = None,
    transcription_provider: TranscriptionProvider | None = None,
    speech_provider: SpeechSynthesisProvider | None = None,
    speech_profiles: TrustedVoiceProfiles | None = None,
    mcp_admin: MCPRegistryAdmin | None = None,
    speaker_embedder: SpeakerEmbeddingProvider | None = None,
    profile_store: VoiceProfileStore | None = None,
    clock: Callable[[], datetime] = utc_now,
    durable: DurableState | None = None,
    startup: StartupReport | None = None,
    credentials: CredentialReport | None = None,
    wake_transcriber: TranscriptionProvider | None = None,
    voice_installer: VoiceModelInstaller | None = None,
    step_up_writer: Callable[[str], None] | None = None,
    neural_voice: TinyAvaEngine | None = None,
) -> DesktopRuntime:
    """Compose the runtime from trusted configuration.

    ``wake_transcriber`` (tests / trusted composition) must be a LOCAL
    recognizer; production uses the local voice stack's recognizer only.

    ``mcp_admin`` exists so a trusted composition/test can pre-register tools;
    the runtime keeps only ``mcp_admin.reader()``. Production passes nothing,
    which yields an empty registry (no connectors are configured)."""

    extra_speech_providers: list[SpeechSynthesisProvider] = []
    local_wake = wake_transcriber
    azure_region = AzureRegionSource()
    if speech_provider is None and speech_profiles is None:
        configured = openrouter_speech_from_settings(settings)
        if configured is None:
            configured = fish_speech_from_settings(settings)
        if configured is not None:
            speech_provider, speech_profiles = configured
        persian = (
            gemini_speech_from_settings(settings)
            if settings.openrouter_api_key is None
            else None
        )
        if persian is not None:
            gemini_provider, gemini_profile = persian
            fish_profiles = (
                list(speech_profiles.list_profiles()) if speech_profiles else []
            )
            speech_profiles = TrustedVoiceProfiles([*fish_profiles, gemini_profile])
            if speech_provider is None:
                speech_provider = gemini_provider
            else:
                extra_speech_providers.append(gemini_provider)
        azure = azure_speech_from_settings(settings, azure_region)
        if azure is not None:
            azure_provider, azure_profiles = azure
            existing = list(speech_profiles.list_profiles()) if speech_profiles else []
            speech_profiles = TrustedVoiceProfiles([*existing, *azure_profiles])
            if speech_provider is None:
                speech_provider = azure_provider
            else:
                extra_speech_providers.append(azure_provider)
        premium = elevenlabs_speech_from_settings(settings)
        if premium is not None:
            premium_provider, premium_profile = premium
            existing = list(speech_profiles.list_profiles()) if speech_profiles else []
            speech_profiles = TrustedVoiceProfiles([*existing, premium_profile])
            if speech_provider is None:
                speech_provider = premium_provider
            else:
                extra_speech_providers.append(premium_provider)
    voice_readiness = "ready" if speaker_embedder is not None else "disabled"
    if (
        speaker_embedder is None
        and profile_store is None
        and transcription_provider is None
        and settings.voice_identity_enabled
    ):
        from sam.voice_local.factory import (
            local_voice_from_settings,
            local_voice_readiness,
        )
        from sam.voice_local.registry import default_model_root

        stack = local_voice_from_settings(settings)
        if stack is not None:
            speaker_embedder = stack.embedder
            profile_store = stack.store
            transcription_provider = stack.transcriber
            local_wake = stack.wake_transcriber
            voice_readiness = "ready"
        else:
            voice_readiness = local_voice_readiness(settings)
        if voice_installer is None and voice_readiness in (
            "ready",
            "models_missing",
        ):
            # Knows only where the pinned models go; installs nothing unless
            # the owner explicitly starts it from the app.
            voice_installer = VoiceModelInstaller(
                default_model_root(),
                required_models(settings),
                installed=voice_readiness != "models_missing",
            )
    raw_transcriber = transcription_provider
    if transcription_provider is not None:
        # Lets the user's language preference nudge the recognizer, per request.
        transcription_provider = HintedTranscriptionProvider(transcription_provider)
    admin = mcp_admin or MCPRegistryAdmin()
    runtime = DesktopRuntime(
        settings=settings,
        agent=agent,
        agent_configured=(
            agent_configured
            if agent_configured is not None
            else (model_router.any_usable() if model_router is not None else False)
        ),
        mcp_registry=admin.reader(),
        transcription_provider=transcription_provider,
        speech_provider=speech_provider,
        model_router=model_router,
        model_settings=model_settings,
        speech_profiles=speech_profiles,
        extra_speech_providers=extra_speech_providers,
        speaker_embedder=speaker_embedder,
        profile_store=profile_store,
        clock=clock,
        durable=durable,
        startup=startup,
        credentials=credentials,
        voice_readiness=voice_readiness,
        voice_installer=voice_installer,
        step_up_writer=step_up_writer,
        neural_voice=neural_voice,
    )
    # The Azure region is an owner choice (closed list), read per request.
    azure_region.reader = runtime.owner_settings.choice
    # Wake detection needs owner identity too: without it no turn could ever
    # be verified, so there is nothing to wake for. Development Voice Test Mode
    # needs only the local recognizer (identity is bypassed, visibly).
    if runtime.identity is not None or (
        local_wake is not None and settings.voice_identity_mode == "development_bypass"
    ):
        runtime.wake_transcriber = local_wake
        if runtime.owner_settings.voice_activation():
            runtime.warm_wake_recognizer()
    # Language lock: local recognizers may only choose an allowed language.
    for recognizer in (raw_transcriber, local_wake):
        if recognizer is not None and hasattr(recognizer, "language_chooser"):
            recognizer.language_chooser = runtime.language.lock.choose_stt_language
    return runtime


__all__ = [
    "DEFAULT_SPEECH_PROFILE",
    "KNOWLEDGE_COLLECTION",
    "LOCAL_PRINCIPAL",
    "ActivityLog",
    "DesktopRuntime",
    "bootstrap_grants",
    "bootstrap_identity",
    "build_desktop_runtime",
    "PERSIAN_SPEECH_PROFILE",
    "AZURE_SPEECH_PROFILES",
    "AzureRegionSource",
    "azure_speech_from_settings",
    "elevenlabs_speech_from_settings",
    "fish_speech_from_settings",
    "gemini_speech_from_settings",
    "openrouter_speech_from_settings",
]


def _import_legacy_memories(engine: Any, legacy: MemoryStore) -> None:
    """One-time: records from the Phase-4 Memory store become owner entries
    (they were only ever created by the owner). Idempotent: runs only while
    Personal Life Memory is empty."""

    from sam.lifememory.models import Domain

    records = list(getattr(legacy, "_memories", {}).values())
    if not records or engine.store.count():
        return
    for record in records:
        try:
            domain = Domain.PROJECT if record.project_id else Domain.PERSONAL_CONTEXT
            scope = f"project:{record.project_id}" if record.project_id else "global"
            engine.add_manual(record.content[:1000], domain, scope)
        except (ValueError, AttributeError):
            continue
