"""The fixed, typed desktop routes (``/desktop/v1``).

There is deliberately no generic route: no "call any engine method", no URL
or path parameter that selects a target, no shell, no file-read. Each handler
composes one *existing* engine operation, with the principal taken from the
trusted runtime, and translates the result into a safe shape. Authorization
decisions come exclusively from the engines' own ``PermissionEngine`` calls;
nothing here computes, caches, or overrides an ALLOW.
"""

from __future__ import annotations

import base64
import binascii
import contextlib
import inspect
import re
from collections.abc import Sequence
from datetime import datetime
from typing import Any, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import ValidationError

from sam.agent.errors import AgentError
from sam.agent.models import AgentRequest
from sam.desktop.conversation import ContextualVoiceAgent, accepts_context
from sam.desktop.knowledge_api import ground_for
from sam.desktop.models import (
    MAX_ACTIVITY_ITEMS,
    MAX_SNIPPET_CHARS,
    ActivityItem,
    ActivityResponse,
    Challenge,
    ChatRequest,
    ChatResponse,
    CitationInfo,
    ConfirmationDecisionRequest,
    DecisionResponse,
    GrantInfo,
    HealthState,
    KnowledgeHit,
    KnowledgeIngestRequest,
    KnowledgeIngestResponse,
    KnowledgeListResponse,
    KnowledgeQueryRequest,
    KnowledgeQueryResponse,
    KnowledgeRemoveRequest,
    MemoryItem,
    MemoryResponse,
    MemorySearchRequest,
    OperationResult,
    OperationStatus,
    PermissionsResponse,
    ResourceInfo,
    RevokeGrantRequest,
    ServerInfo,
    SourceLocation,
    SpeakRequest,
    SpeakResponse,
    SpeechProfile,
    StatusResponse,
    SubsystemHealthItem,
    SystemHealthItem,
    ToolInfo,
    ToolsResponse,
    VoiceActivationRequest,
    VoiceActivationResponse,
    VoiceConversationEndRequest,
    VoiceResponse,
    VoiceStreamRequest,
    VoiceStreamResponse,
    VoiceUtteranceRequest,
    VoiceWakeRequest,
    VoiceWakeResponse,
)
from sam.desktop.research_flow import research_for, strip_source_tags, used_sources
from sam.desktop.runtime import (
    KNOWLEDGE_COLLECTION,
    DesktopRuntime,
    bootstrap_identity,
)
from sam.desktop.security import (
    bridge_runtime,
    owner_bridge_runtime,
    status_bridge_runtime,
)
from sam.desktop.voice_mode import identity_bypass_applies
from sam.knowledge.grounding import Citation, strip_citation_tags, used_citations
from sam.knowledge.models import (
    GetResourceRequest as _Unused,  # noqa: F401  (kept out of the public surface)
)
from sam.knowledge.models import (
    IngestionStatus,
    IngestResourceRequest,
    KnowledgeResource,
    ListResourcesRequest,
    RemoveResourceRequest,
    ResourceSourceKind,
    ResourceType,
    RetrievalQuery,
    RetrieveRequest,
)
from sam.language.catalog import SUPPORTED_LANGUAGE_CODES, LanguageCode
from sam.language.hint import language_hint_scope
from sam.language.lock import correction_note, language_slip_reply, reply_violation
from sam.language.policy import LanguageDecision, LanguagePreference
from sam.memory.models import Memory
from sam.memory.models import RetrievalQuery as MemoryQuery
from sam.models.adapter import privacy_scope
from sam.models.models import PrivacyClass
from sam.permissions.errors import ConfirmationError, GrantNotFoundError
from sam.permissions.models import ConfirmationStatus, GrantStatus, RiskLevel
from sam.permissions.policy import classify
from sam.system.health import Component, Overall, system_health
from sam.tts.agent_boundary import SpeechProposal
from sam.tts.models import TTSStatus
from sam.voice.agent_boundary import VoiceAgentBoundary
from sam.voice.audio import validate_audio
from sam.voice.models import (
    AudioFormat,
    AudioInput,
    TranscriptionRequest,
    VoiceProcessingRequest,
    VoiceProcessingStatus,
)
from sam.voice.speaking_style import VOICE_STYLE, spoken_text
from sam.voice.wake import (
    MAX_WAKE_SECONDS,
    MIN_WAKE_SECONDS,
    detect_wake,
    is_stop_phrase,
)
from sam.voice_identity.policy import SpeakerClass

router = APIRouter(prefix="/desktop/v1", tags=["desktop"])
_runtime = Depends(bridge_runtime)
# Owner-bound routes: refused while Guest Mode is active (see security.py).
_owner_runtime = Depends(owner_bridge_runtime)
# Status stays answerable while startup is BLOCKED (it says why).
_status_runtime = Depends(status_bridge_runtime)

_PRIVACY = {
    "normal": PrivacyClass.NORMAL,
    "personal": PrivacyClass.PERSONAL,
    "private": PrivacyClass.PRIVATE,
}
_AGENT_MESSAGES = {
    "blocked_by_policy": (
        "Sam's privacy or content policy blocked this request. "
        "Nothing was sent to any provider."
    ),
    "provider_policy_limit": (
        "The AI provider declined this request under its own policy."
    ),
    "invalid_request": "That message couldn't be processed.",
    "provider_authentication_failed": "Sam's language model isn't configured.",
    "provider_timeout": "The language model timed out.",
    "provider_unavailable": "The language model is unavailable.",
    "provider_rate_limited": "The language model rate limit was reached.",
    "provider_overloaded": "The language model is overloaded.",
    "provider_server_error": "The language model had a server error.",
    "provider_request_failed": "The language model request failed.",
    "malformed_provider_response": "The language model returned an invalid response.",
    "agent_execution_failed": "Sam couldn't complete that request.",
}
_MESSAGES = {
    "permission_denied": "Sam isn't permitted to do that.",
    "confirmation_required": "This needs your confirmation.",
    "confirmation_invalid": "That confirmation is no longer valid.",
    "secret_detected": "That looked like it contained a secret, so it was withheld.",
    "unsupported_resource_type": "That file type isn't supported.",
    "resource_too_large": "That file is too large.",
    "parsing_error": "That file couldn't be read.",
    "extraction_error": "No readable text was found in that file.",
    "duplicate_resource": "That file is already in Knowledge.",
    "resource_not_found": "That item no longer exists.",
    "invalid_encoding": "The file data was malformed.",
    "not_configured": "That capability isn't configured.",
    "transcription_error": "Speech recognition failed.",
    "transcription_timeout": "Speech recognition timed out.",
    "invalid_transcript": "Speech recognition returned an unusable result.",
    "empty_transcript": "No speech was recognised.",
    "malformed_audio": "The recording couldn't be read.",
    "unsupported_audio": "That audio format isn't supported.",
    "audio_too_large": "The recording is too long.",
    "audio_duration": "The recording is too long.",
    "session_limit": "The voice session is full; try again.",
    "text_invalid": "That text can't be spoken.",
    "text_too_large": "That text is too long to read aloud.",
    "unknown_profile": "That voice isn't available.",
    "profile_disabled": "That voice isn't available.",
    "authentication_error": "The voice service rejected Sam's credentials.",
    "rate_limited": "The voice service is rate limited.",
    "timeout": "The voice service timed out.",
    "provider_error": "The voice service had a problem.",
    "invalid_audio": "The voice service returned unusable audio.",
    "output_too_large": "The generated audio was too large.",
    "agent_error": "Sam couldn't reply to that.",
    "speaker_not_recognized": "I couldn't verify that this is you. Try again.",
    "profile_load_failed": "Owner voice profile couldn't be loaded.",
    "profile_schema_mismatch": (
        "The saved owner voice profile has an incompatible format."
    ),
    "profile_model_mismatch": (
        "The saved owner voice profile uses different voice processing."
    ),
    "guest_session_invalid": "Guest Mode has ended. Ask the owner to start it again.",
    "audio_too_quiet": "That recording is too quiet. Please try again.",
    "audio_clipped": "That recording is distorted. Move back from the microphone.",
    "voice_not_enrolled": "Set up your voice so Sam can recognize you.",
    "voice_identity_unavailable": "Sam can't check your voice right now.",
    "wake_recognizer_unavailable": (
        "Sam's local wake listener is unavailable. Check voice components in Settings."
    ),
    "guest_not_allowed": "Owner voice is unavailable in Guest Mode.",
    "voice_not_heard": "Sam didn't catch that.",
    "voice_activation_off": "Voice activation is off.",
    "conversation_ended": "Okay.",
    "voice_conversation_ended": (
        "That voice conversation ended. Please start a new request."
    ),
    "voice_conversation_busy": "Sam is still finishing the previous voice request.",
    "identity_not_configured": "Voice needs owner voice identity to be set up first.",
    "language_unsupported": "No trusted voice speaks that language: text only.",
}
_DEFAULT_MESSAGE = "The request couldn't be completed."


def _message(code: str | None) -> str | None:
    return None if code is None else _MESSAGES.get(code, _DEFAULT_MESSAGE)


def _iso(value: datetime | None) -> str | None:
    return None if value is None else value.isoformat()


def _challenge(
    runtime: DesktopRuntime, confirmation_id: str | None
) -> Challenge | None:
    """Describe a pending confirmation from the *existing* confirmation
    record. Display-only; every field comes from the backend's record."""

    if confirmation_id is None:
        return None
    record = runtime.confirmations.get(confirmation_id)
    if record is None or record.principal != runtime.principal:
        return None
    return Challenge(
        confirmation_id=record.confirmation_id,
        action=record.action.value,
        resource=record.resource.value,
        scope=record.scope.as_text(),
        risk=record.risk.value,
        target=record.target,
        reason=record.reason,
        expires_at=record.expires_at.isoformat(),
    )


def _result(
    runtime: DesktopRuntime,
    *,
    permission: str | None,
    ok: bool,
    reason: str | None,
    confirmation_id: str | None,
    reference: str | None,
) -> OperationResult:
    """One translation for every engine's (permission outcome, success,
    category, confirmation) into the UI's five-state status."""

    if permission == "confirm_required":
        return OperationResult(
            status="confirmation_required",
            reason_code="confirmation_required",
            message=_message("confirmation_required"),
            reference_id=reference,
            challenge=_challenge(runtime, confirmation_id),
        )
    if permission == "deny":
        return OperationResult(
            status="denied",
            reason_code=reason or "permission_denied",
            message=_message(reason or "permission_denied"),
            reference_id=reference,
        )
    if ok:
        return OperationResult(status="ok", reference_id=reference)
    status: OperationStatus = "rejected" if reason in _REJECTION_REASONS else "failed"
    return OperationResult(
        status=status,
        reason_code=reason or "failed",
        message=_message(reason),
        reference_id=reference,
    )


_REJECTION_REASONS = frozenset(
    {
        "secret_detected",
        "unsupported_resource_type",
        "resource_too_large",
        "parsing_error",
        "extraction_error",
        "resource_not_found",
        "invalid_encoding",
        "duplicate_resource",
        "text_invalid",
        "text_too_large",
        "unknown_profile",
        "profile_disabled",
        "language_unsupported",
        "malformed_audio",
        "unsupported_audio",
        "audio_too_large",
        "audio_duration",
        "empty_transcript",
    }
)


def _resource_info(resource: KnowledgeResource) -> ResourceInfo:
    return ResourceInfo(
        resource_id=resource.resource_id,
        name=resource.name,
        resource_type=resource.resource_type.value,
        size_bytes=resource.size_bytes,
        chunk_count=resource.chunk_count,
        created_at=resource.created_at.isoformat(),
    )


def _memory_item(memory: Memory) -> MemoryItem:
    return MemoryItem(
        memory_id=memory.memory_id,
        memory_type=memory.memory_type.value,
        content=memory.content,
        source=memory.source.value,
        confidence=memory.confidence.value,
        created_at=memory.created_at.isoformat(),
        tags=list(memory.tags),
    )


def _citations(items: Sequence[Citation]) -> list[CitationInfo]:
    return [
        CitationInfo(
            resource_id=c.resource_id,
            document=c.document,
            page=c.page,
            section=c.section,
            snippet=c.snippet,
        )
        for c in items
    ]


def _decode(data: str) -> bytes | None:
    try:
        return base64.b64decode(data, validate=True)
    except (binascii.Error, ValueError):
        return None


# ---------------------------------------------------------------- status


def _profile_languages(runtime: DesktopRuntime, profile_id: str) -> list[str]:
    known = runtime.speech_profile_languages.get(profile_id, frozenset({"en"}))
    languages = ("fa", "en", *sorted(SUPPORTED_LANGUAGE_CODES - {"fa", "en"}))
    return [lang for lang in languages if lang in known]


@router.get("/status", response_model=StatusResponse)
def status(runtime: DesktopRuntime = _status_runtime) -> StatusResponse:
    from dataclasses import asdict

    from sam.desktop.models import ModelIssue
    from sam.models.diagnostics import model_blocker

    registry = runtime.mcp_registry
    tools = registry.list_tools()
    servers = registry.list_servers()
    ready = runtime.agent_configured
    return StatusResponse(
        backend=HealthState(
            status="ok" if runtime.blocked_reason is None else "degraded",
            service=runtime.settings.app_name,
            environment=runtime.settings.app_env,
        ),
        agent="configured" if ready else "not_configured",
        model_issue=None
        if ready
        else ModelIssue(**asdict(model_blocker(runtime.model_router))),
        knowledge="available",
        memory="available",
        tools="configured" if tools else "foundation_ready",
        tool_count=len(tools),
        server_count=len(servers),
        voice_input="configured" if runtime.voice_boundary else "not_configured",
        speech_output="configured"
        if runtime.speech_boundary
        or (
            runtime.owner_settings.voice_responses()
            and runtime.sam_speech.status("en").state == "SAM_VOICE_READY"
        )
        else "not_configured",
        speech_profiles=[
            SpeechProfile(
                profile_id=p,
                languages=_profile_languages(runtime, p),
            )
            for p in runtime.speech_profile_ids
        ],
        computer_control="foundation_ready",
        coding_agent="foundation_ready",
        on_device=runtime.owner_settings.choice("model.routing_mode")
        in ("local_private", "offline_only"),
        voice_identity="configured"
        if runtime.identity is not None
        else "not_configured",
        persian_tts=(
            "configured"
            if any("fa" in v for v in runtime.speech_profile_languages.values())
            else "not_configured"
        ),
        principal_label=runtime.principal.id,
        health=_health(runtime),
        voice_activation=_voice_activation(runtime),
        voice_identity_mode=runtime.voice_identity_mode,
    )


_OVERALL: dict[Overall, Literal["ready", "degraded", "blocked"]] = {
    Overall.READY: "ready",
    Overall.DEGRADED: "degraded",
    Overall.BLOCKED: "blocked",
}
_COMPONENT: dict[
    Component,
    Literal[
        "ok",
        "in_memory",
        "not_configured",
        "disabled",
        "degraded",
        "unavailable",
        "blocked",
    ],
] = {
    Component.OK: "ok",
    Component.IN_MEMORY: "in_memory",
    Component.NOT_CONFIGURED: "not_configured",
    Component.DISABLED: "disabled",
    Component.DEGRADED: "degraded",
    Component.UNAVAILABLE: "unavailable",
    Component.BLOCKED: "blocked",
}


def _health(runtime: DesktopRuntime) -> SystemHealthItem:
    health = system_health(runtime)
    return SystemHealthItem(
        status=_OVERALL[health.status],
        phase=health.phase,
        reason_code=health.reason_code,
        storage_mode="sqlite" if health.storage_mode == "sqlite" else "memory",
        schema_version=health.schema_version,
        last_backup_at=health.last_backup_at,
        backup_count=health.backup_count,
        scheduler=health.scheduler,
        reconciliation_required=health.reconciliation_required,
        subsystems=[
            SubsystemHealthItem(
                name=s.name, status=_COMPONENT[s.status], reason_code=s.reason_code
            )
            for s in health.subsystems
        ],
    )


# ------------------------------------------------------------------ chat


_COMMAND_LABEL = {
    "remember": "Memory saved",
    "summary": "Memory summary",
    "recall": "Memory recalled",
    "forget": "Memory forgotten",
    "why": "Memory explained",
    "temporary": "Temporary conversation changed",
}


_SELF_IMPROVE = re.compile(
    r"^\s*(?:hey\s+)?sam[,،:]?\s+(?:please\s+|can\s+you\s+|could\s+you\s+)?"
    r"improve\s+(?P<goal>.{8,300}?)[.!?]?\s*$",
    re.IGNORECASE | re.S,
)


_CONTINUE_IMPROVING = re.compile(
    r"^\s*(?:hey\s+)?sam[,،:]?\s+(?:continue|finish|check\s+on)\s+(?:the\s+|your\s+)?"
    r"(?:self[-\s]?)?improvement[.!?]?\s*$",
    re.IGNORECASE,
)


def _self_improvement(runtime: DesktopRuntime, message: str) -> Any:
    """ "Sam, improve …" in a development build: Sam's own bounded loop. Only
    the owner's typed message starts it (never web, tool or model text)."""

    worker = getattr(runtime, "improvement_worker", None)
    if worker is None:
        return None
    if _CONTINUE_IMPROVING.match(message):
        outcome = worker.proceed(wait=2.0)
        runtime.activity.add("improvement", "Self-improvement", outcome.status)
        return outcome
    match = _SELF_IMPROVE.match(message)
    if match is None:
        return None
    outcome = worker.start(match.group("goal"))
    runtime.activity.add("improvement", "Self-improvement", outcome.status)
    return outcome


def _owner_command(
    runtime: DesktopRuntime, message: str, language: str, ref: str
) -> str | None:
    commands = getattr(runtime, "memory_commands", None)
    if commands is not None:
        found = commands.handle(message, language, conversation_ref=ref)
        if found is not None:
            # Readable History: one coherent entry, never the content.
            runtime.activity.add(
                "memory", _COMMAND_LABEL.get(found.kind, "Memory"), "completed"
            )
            return str(found.reply)
    improvements = getattr(runtime, "improvement_commands", None)
    if improvements is not None:
        proposal = improvements.handle(message, language)
        if proposal is not None:
            runtime.activity.add(
                "improvement", "Improvement proposal opened", "completed"
            )
            return str(proposal.reply)
    return None


def _owner_context(
    runtime: DesktopRuntime,
    message: str,
    thread_id: str | None,
    *,
    history_text: str = "",
    earlier_turns: bool = False,
) -> Any:
    """ONE trusted owner-context block for this turn: response style,
    continuity (recent conversations, active project) and Personal Life
    Memory. Never the whole store; never authority."""

    builder = getattr(runtime, "continuity", None)
    if builder is not None:
        try:
            return builder.build(
                message,
                thread_id=thread_id,
                history_text=history_text,
                earlier_turns=earlier_turns,
            )
        except Exception:  # continuity must never break a conversation
            return None
    personal = getattr(runtime, "personalizer", None)
    if personal is None:
        return None
    try:
        built = personal.build(message, history=history_text)
    except Exception:
        return None
    from sam.continuity.context import OwnerContext

    return OwnerContext(built.text, built.personal, (), (), built.chars)


def _voice_personal(
    runtime: DesktopRuntime,
    message: str,
    history: str,
    thread_id: str | None = None,
    fresh: bool = False,
) -> tuple[str | None, bool]:
    owner = _owner_context(
        runtime, message, thread_id, history_text=history, earlier_turns=fresh
    )
    if owner is None:
        return None, False
    return owner.text, owner.personal


def _record(
    runtime: DesktopRuntime,
    thread_id: str | None,
    owner_text: str,
    reply: str | None,
    channel: str,
    language: str | None,
) -> None:
    """Readable History + continuity: persist the exchange (trusted code;
    nothing in a Temporary conversation; secret-looking text never)."""

    builder = getattr(runtime, "continuity", None)
    if builder is None or not thread_id:
        return
    with contextlib.suppress(Exception):
        builder.record(thread_id, owner_text, reply, channel=channel, language=language)


def _accepts_history(agent: object) -> bool:
    try:
        return "history" in inspect.signature(agent.execute).parameters  # type: ignore[attr-defined]
    except (AttributeError, TypeError, ValueError):
        return False


def _learn(runtime: DesktopRuntime, message: str, ref: str) -> None:
    """After a successful turn: learn from the OWNER's words only (never
    Sam's reply, documents or tool output), unless temporary."""

    engine = getattr(runtime, "life_memory", None)
    if engine is None:
        return
    try:
        report = engine.observe(
            message,
            conversation_ref=ref,
            temporary=runtime.owner_settings.choice("memory.temporary") == "on",
        )
    except Exception:
        return
    if report.stored or report.updated:
        runtime.activity.add("memory", "Memory updated from conversation", "completed")


@router.post("/chat", response_model=ChatResponse)
def chat(
    payload: ChatRequest, runtime: DesktopRuntime = _owner_runtime
) -> ChatResponse:
    response = _chat(payload, runtime)
    # Continuity: every exchange of a thread persists (History) and refreshes
    # the thread's checkpoint, so New Chat / sleep / restart keep context.
    _record(
        runtime,
        payload.thread_id,
        payload.message,
        (response.reply or response.message) if response.status == "ok" else None,
        "text",
        response.language,
    )
    return response


def _chat(payload: ChatRequest, runtime: DesktopRuntime) -> ChatResponse:
    execution_id = uuid4().hex
    language = runtime.language.resolve(payload.language, payload.message)
    # Owner Memory / self-improvement commands: trusted code, before any
    # model, provider-independent ("remember that…", "what do you remember
    # about me?", "forget…", "Sam, improve…").
    improving = _self_improvement(runtime, payload.message)
    if improving is not None:
        return ChatResponse(
            status="ok",
            reply=improving.message,
            reference_id=execution_id,
            language="en",
            direction="ltr",
            challenge=(
                _challenge(runtime, improving.confirmation_id)
                if improving.status == "confirmation_required"
                else None
            ),
        )
    handled = _owner_command(
        runtime, payload.message, language.response_language, execution_id
    )
    if handled is not None:
        return ChatResponse(
            status="ok",
            reply=handled,
            reference_id=execution_id,
            language=language.response_language,
            direction=language.direction,
        )
    if not runtime.agent_configured:
        commands = getattr(runtime, "memory_commands", None)
        recall = (
            commands.recall_from_memory(payload.message, language.response_language)
            if commands
            else None
        )
        if recall is not None:
            return ChatResponse(
                status="ok", reply=recall.reply, reference_id=execution_id,
                language=language.response_language, direction=language.direction,
            )  # fmt: skip
        runtime.activity.add("chat", "Sam request", "not configured")
        return ChatResponse(
            status="not_configured",
            reason_code="not_configured",
            message="Sam's language model isn't configured.",
        )
    # Knowledge grounding (PermissionEngine READ KNOWLEDGE inside retrieve):
    # only a few relevant passages, framed as untrusted reference data.
    grounding = ground_for(runtime, payload.message)
    # Live web research for current / explicit research requests: Sam-owned
    # bounded fetches; the model only sees the dated evidence block.
    research = research_for(
        runtime, payload.message, payload.thread_id, language.response_language
    )
    if research is not None and research.reply is not None:
        return ChatResponse(
            status="ok", reply=research.reply, reference_id=execution_id,
            language=language.response_language, direction=language.direction,
        )  # fmt: skip
    evidence = "\n\n".join(
        p for p in (grounding.context, research.context if research else None) if p
    )
    # ONE small owner-context block (style + continuity + Personal Life
    # Memory) and this thread's recent turns as working context.
    personal = _owner_context(runtime, payload.message, payload.thread_id)
    context = [
        part for part in (personal.text if personal else None, evidence or None) if part
    ]
    extra: dict[str, Any] = (
        {"context": context} if context and accepts_context(runtime.agent) else {}
    )
    if personal is not None and personal.history and _accepts_history(runtime.agent):
        extra["history"] = personal.history
    privacy = _PRIVACY[payload.privacy]
    if grounding.context or (personal is not None and personal.personal):
        privacy = max(privacy, PrivacyClass.PERSONAL)
    try:
        with privacy_scope(privacy):
            response = runtime.agent.execute(
                AgentRequest(message=payload.message),
                execution_id,
                response_language=language.response_language,
                **extra,
            )
    except AgentError as error:
        runtime.activity.add("chat", "Sam request", "failed")
        return ChatResponse(
            status="failed",
            reason_code=error.error_code,
            message=_AGENT_MESSAGES.get(error.error_code, _DEFAULT_MESSAGE),
            reference_id=execution_id,
        )
    except Exception:
        runtime.activity.add("chat", "Sam request", "failed")
        return ChatResponse(
            status="failed",
            reason_code="agent_execution_failed",
            message=_DEFAULT_MESSAGE,
            reference_id=execution_id,
        )
    if reply_violation(response.message, language_allowed(runtime, language)):
        # Language lock: a reply written in a language that is not active is
        # regenerated ONCE in the active language (a language slip, not a
        # refusal; same provider, same route). Never shown as-is.
        runtime.activity.add("chat", "Language lock", "regenerated")
        try:
            with privacy_scope(privacy):
                response = runtime.agent.execute(
                    AgentRequest(
                        message=payload.message
                        + correction_note(language.response_language)
                    ),
                    execution_id,
                    response_language=language.response_language,
                    **extra,
                )
        except Exception:
            response = None  # type: ignore[assignment]
        if response is None or reply_violation(
            response.message, language_allowed(runtime, language)
        ):
            return ChatResponse(
                status="failed",
                reason_code="language_not_allowed",
                message=language_slip_reply(language.response_language),
                reference_id=execution_id,
            )
    runtime.language.commit(language)
    runtime.activity.add("chat", "Sam request", "completed")
    _learn(runtime, payload.message, execution_id)
    app_commands = getattr(runtime, "app_commands", None)
    pending = app_commands.take_confirmation(execution_id) if app_commands else None
    if pending is not None:
        # An owner-approved app that requires confirmation: the UI shows the
        # standard confirmation dialog; approval retries via /apps/open.
        return ChatResponse(
            status="ok",
            reply=response.message,
            reference_id=execution_id,
            language=language.response_language,
            direction=language.direction,
            challenge=_challenge(runtime, pending),
        )
    cited = used_citations(response.message, grounding.citations)
    apps = getattr(runtime, "app_commands", None)
    if apps is not None and apps.handled(execution_id):
        cited = ()
    if cited:
        runtime.activity.add("knowledge", "Answer grounded in Knowledge", "cited")
    web = (
        used_sources(response.message, research.sources)
        if research is not None and research.sources
        else []
    )
    reply_text = strip_citation_tags(response.message) or response.message
    return ChatResponse(
        status="ok",
        reply=strip_source_tags(reply_text) if web else reply_text,
        sources=web,
        citations=_citations(cited),
        reference_id=execution_id,
        language=language.response_language,
        direction=language.direction,
    )


# ------------------------------------------------------------- knowledge


@router.get("/knowledge/resources", response_model=KnowledgeListResponse)
def knowledge_list(runtime: DesktopRuntime = _owner_runtime) -> KnowledgeListResponse:
    result = runtime.knowledge.list_resources(
        ListResourcesRequest(
            principal=runtime.principal, collection_id=KNOWLEDGE_COLLECTION
        )
    )
    base = _result(
        runtime,
        permission=result.permission_outcome.value,
        ok=result.outcome.value == "success",
        reason=result.error_category.value if result.error_category else None,
        confirmation_id=result.confirmation_id,
        reference=result.operation_id,
    )
    return KnowledgeListResponse(
        **base.model_dump(), resources=[_resource_info(r) for r in result.resources]
    )


@router.post("/knowledge/query", response_model=KnowledgeQueryResponse)
def knowledge_query(
    payload: KnowledgeQueryRequest, runtime: DesktopRuntime = _owner_runtime
) -> KnowledgeQueryResponse:
    try:
        query = RetrievalQuery(
            query=payload.query, collection_id=KNOWLEDGE_COLLECTION, top_k=payload.top_k
        )
    except ValidationError:
        return KnowledgeQueryResponse(status="rejected", reason_code="text_invalid")
    result = runtime.knowledge.retrieve(
        RetrieveRequest(principal=runtime.principal, query=query)
    )
    runtime.activity.add(
        "knowledge", "Knowledge searched", result.permission_outcome.value
    )
    base = _result(
        runtime,
        permission=result.permission_outcome.value,
        ok=result.outcome.value == "success",
        reason=result.error_category.value if result.error_category else None,
        confirmation_id=result.confirmation_id,
        reference=result.operation_id,
    )
    hits = [
        KnowledgeHit(
            resource_id=item.resource.resource_id,
            resource_name=item.resource.name,
            resource_type=item.resource.resource_type.value,
            chunk_id=item.chunk.chunk_id,
            score=round(float(item.score), 4),
            snippet=item.chunk.text[:MAX_SNIPPET_CHARS],
            # Provenance is copied field-for-field from the backend location;
            # an absent field stays absent (never inferred or defaulted).
            location=SourceLocation(
                page_number=item.location.page_number,
                section_title=item.location.section_title,
                paragraph_index=item.location.paragraph_index,
                character_start=item.location.character_start,
                character_end=item.location.character_end,
            ),
        )
        for item in result.results
    ]
    return KnowledgeQueryResponse(**base.model_dump(), hits=hits)


@router.post("/knowledge/ingest", response_model=KnowledgeIngestResponse)
def knowledge_ingest(
    payload: KnowledgeIngestRequest, runtime: DesktopRuntime = _owner_runtime
) -> KnowledgeIngestResponse:
    content = _decode(payload.content_base64)
    if content is None or not content:
        return KnowledgeIngestResponse(
            status="rejected",
            reason_code="invalid_encoding",
            message=_message("invalid_encoding"),
        )
    try:
        request = IngestResourceRequest(
            principal=runtime.principal,
            collection_id=KNOWLEDGE_COLLECTION,
            name=payload.name,
            declared_resource_type=ResourceType(payload.resource_type),
            source_kind=ResourceSourceKind.UPLOAD,
            source_label=payload.name,
            content=content,
        )
    except ValidationError:
        return KnowledgeIngestResponse(
            status="rejected",
            reason_code="resource_too_large",
            message=_message("resource_too_large"),
        )
    result = runtime.knowledge.ingest(request, confirmation_id=payload.confirmation_id)
    runtime.activity.add("knowledge", "Knowledge ingest", result.status.value)
    permission = result.permission_outcome.value
    reason = result.error_category.value if result.error_category else None
    if result.status is IngestionStatus.DUPLICATE:
        reason = "duplicate_resource"
    base = _result(
        runtime,
        permission=permission,
        ok=result.status in (IngestionStatus.SUCCESS, IngestionStatus.DUPLICATE),
        reason=reason,
        confirmation_id=result.confirmation_id,
        reference=result.operation_id,
    )
    if result.status is IngestionStatus.DUPLICATE:
        base = base.model_copy(update={"message": _message("duplicate_resource")})
    return KnowledgeIngestResponse(
        **base.model_dump(),
        resource=_resource_info(result.resource) if result.resource else None,
        duplicate_of=result.duplicate_of,
    )


@router.post("/knowledge/remove", response_model=OperationResult)
def knowledge_remove(
    payload: KnowledgeRemoveRequest, runtime: DesktopRuntime = _owner_runtime
) -> OperationResult:
    try:
        request = RemoveResourceRequest(
            principal=runtime.principal,
            collection_id=KNOWLEDGE_COLLECTION,
            resource_id=payload.resource_id,
        )
    except ValidationError:
        return OperationResult(status="rejected", reason_code="resource_not_found")
    result = runtime.knowledge.remove_resource(
        request, confirmation_id=payload.confirmation_id
    )
    runtime.activity.add(
        "knowledge", "Knowledge removal", result.permission_outcome.value
    )
    return _result(
        runtime,
        permission=result.permission_outcome.value,
        ok=result.removed,
        reason=result.error_category.value if result.error_category else None,
        confirmation_id=result.confirmation_id,
        reference=result.operation_id,
    )


# ---------------------------------------------------------------- memory


@router.post("/memory/search", response_model=MemoryResponse)
def memory_search(
    payload: MemorySearchRequest, runtime: DesktopRuntime = _owner_runtime
) -> MemoryResponse:
    """Read-only. There is intentionally no write route: nothing the UI does
    (chat, documents, voice) becomes a memory automatically."""

    query = MemoryQuery(principal=runtime.principal, text=payload.text, limit=50)
    found = runtime.memory.retrieve(query)
    working = runtime.memory.list_working(principal=runtime.principal)
    return MemoryResponse(
        status="ok",
        items=[_memory_item(r.memory) for r in found.items],
        working=[
            MemoryItem(
                memory_id=w.key,
                memory_type="working",
                content=w.content,
                source="session",
                confidence="n/a",
                created_at=w.created_at.isoformat(),
            )
            for w in working
        ],
    )


# ----------------------------------------------------------------- tools


@router.get("/tools", response_model=ToolsResponse)
def tools(runtime: DesktopRuntime = _owner_runtime) -> ToolsResponse:
    """Read-only view of the trusted MCP registry. There is no route that can
    register, enable, disable, or edit a tool, and no admin handle exists in
    this runtime."""

    registry = runtime.mcp_registry
    listed = registry.list_tools()
    return ToolsResponse(
        state="configured" if listed else "foundation_ready",
        servers=[
            ServerInfo(server_id=s.server_id, display_name=s.display_name)
            for s in registry.list_servers()
        ],
        tools=[
            ToolInfo(
                tool_id=str(t.tool_id),
                server_id=t.server_id,
                description=t.description,
                permission_resource=t.binding.resource.value,
                permission_action=t.binding.action.value,
                enabled=t.enabled,
                verification_required=t.verification_required,
                credential_configured=t.credential is not None,
            )
            for t in listed
        ],
    )


# ----------------------------------------------------------- permissions


@router.get("/permissions", response_model=PermissionsResponse)
def permissions(runtime: DesktopRuntime = _owner_runtime) -> PermissionsResponse:
    grants = runtime.grants.list_grants(runtime.principal)
    infos = []
    for g in sorted(grants, key=lambda g: g.grant_id):
        entry = classify(g.resource, g.action)
        infos.append(
            GrantInfo(
                grant_id=g.grant_id,
                resource=g.resource.value,
                action=g.action.value,
                scope=g.scope.as_text(),
                status="active" if g.status is GrantStatus.ACTIVE else "revoked",
                expires_at=_iso(g.expires_at),
                requires_confirmation=g.always_require_confirmation
                or bool(entry and entry.requires_confirmation),
                origin=g.metadata.get("origin"),
            )
        )
    return PermissionsResponse(grants=infos)


@router.post("/permissions/revoke", response_model=OperationResult)
def revoke(
    payload: RevokeGrantRequest, runtime: DesktopRuntime = _owner_runtime
) -> OperationResult:
    """Revocation only ever *removes* authority, so it is safe to expose.
    There is no create-grant route."""

    grant = runtime.grants.get_grant(payload.grant_id)
    if grant is None or grant.principal != runtime.principal:
        return OperationResult(
            status="rejected",
            reason_code="resource_not_found",
            message=_message("resource_not_found"),
        )
    try:
        runtime.grants.revoke_grant(payload.grant_id, now=runtime.clock())
    except GrantNotFoundError:
        return OperationResult(
            status="rejected",
            reason_code="resource_not_found",
            message=_message("resource_not_found"),
        )
    if grant.metadata.get("origin") == "desktop_bootstrap":
        # Phase 17: the owner's revocation of a trusted default must survive a
        # restart (otherwise a restart would silently restore the access).
        runtime.owner_settings.revoke_bootstrap_grant(
            bootstrap_identity(grant.resource, grant.action, grant.scope)
        )
    elif grant.metadata.get("origin") == "owner_speech_mode":
        runtime.sam_speech.configure(False, False)
    runtime.activity.add("permission", "Grant revoked", "revoked")
    return OperationResult(status="ok")


# -------------------------------------------------------------- activity


_KIND_LABELS = {
    ("knowledge", "read"): "Knowledge read",
    ("knowledge", "write"): "Knowledge ingest",
    ("knowledge", "delete"): "Knowledge removal",
    ("professional", "read"): "Professional read",
    ("professional", "write"): "Professional ingest",
    ("professional", "update"): "Professional review",
    ("professional", "delete"): "Professional removal",
    ("proactive", "read"): "Automations read",
    ("proactive", "create"): "Automation created",
    ("proactive", "update"): "Automation updated",
    ("proactive", "execute"): "Automation run",
    ("proactive", "delete"): "Automation deletion",
    ("career", "read"): "Career read",
    ("career", "create"): "Career draft created",
    ("career", "update"): "Career draft updated",
    ("career", "submit"): "Application submission",
    ("career", "send"): "Outreach send",
    ("career", "delete"): "Application withdrawal",
    ("voice", "create"): "Voice session",
    ("voice", "read"): "Voice processed",
    ("voice", "update"): "Voice session",
    ("speech_synthesis", "send"): "Speech generation",
}
_OUTCOME_LABELS = {
    "allow": "allowed",
    "deny": "denied",
    "confirm_required": "confirmation requested",
}


@router.get("/activity", response_model=ActivityResponse)
def activity(runtime: DesktopRuntime = _owner_runtime) -> ActivityResponse:
    """Current-session activity only: PermissionEngine audit events for the
    local principal plus the desktop's own content-free log. Nothing here can
    contain message text, prompts, credentials, or document content."""

    items: list[ActivityItem] = []
    for event in runtime.permission_audit.list_events():
        if event.principal != runtime.principal:
            continue
        label = _KIND_LABELS.get(
            (event.resource.value, event.action.value),
            f"{event.resource.value} {event.action.value}",
        )
        items.append(
            ActivityItem(
                timestamp=event.occurred_at.isoformat(),
                kind="permission",
                label=f"Permission checked: {label}",
                outcome=_OUTCOME_LABELS.get(event.outcome.value, event.outcome.value),
                risk=event.risk.value,
            )
        )
    for record in runtime.activity.items():
        items.append(
            ActivityItem(
                timestamp=record.timestamp.isoformat(),
                kind=record.kind,
                label=record.label,
                outcome=record.outcome,
            )
        )
    if runtime.identity is not None:
        for entry in runtime.identity.audit.events():
            items.append(
                ActivityItem(
                    timestamp=entry.occurred_at.isoformat(),
                    kind="voice_identity",
                    label=entry.event.replace("_", " ").capitalize(),
                    outcome=entry.reason_code,
                )
            )
    items.sort(key=lambda i: i.timestamp, reverse=True)
    return ActivityResponse(items=items[:MAX_ACTIVITY_ITEMS])


# --------------------------------------------------------- confirmations


@router.post("/confirmations/decide", response_model=DecisionResponse)
def decide(
    payload: ConfirmationDecisionRequest, runtime: DesktopRuntime = _owner_runtime
) -> DecisionResponse:
    """Record a human's approve/deny for ONE pending confirmation.

    This only marks the *existing* confirmation record; it grants nothing.
    The operation must then be retried with the confirmation id, where the
    PermissionEngine re-checks the grant, the exact principal/action/resource/
    scope/target binding, expiry and one-time use.
    """

    record = runtime.confirmations.get(payload.confirmation_id)
    if (
        record is None
        or record.principal != runtime.principal
        or record.status is not ConfirmationStatus.PENDING
    ):
        raise HTTPException(status_code=404, detail={"code": "confirmation_not_found"})
    if payload.approved and record.risk is RiskLevel.CRITICAL:
        verdict = runtime.check_step_up(
            f"confirmation:{payload.confirmation_id}",
            payload.step_up.get_secret_value() if payload.step_up else None,
        )
        if verdict != "ok":
            runtime.activity.add("permission", "Critical approval refused", verdict)
            if verdict == "locked":
                # Too many wrong attempts: the confirmation is denied for good.
                with contextlib.suppress(ConfirmationError):
                    runtime.confirmations.decide(
                        payload.confirmation_id, approved=False, now=runtime.clock()
                    )
            code = {
                "unavailable": "step_up_unavailable",
                "failed": "step_up_failed",
                "locked": "step_up_locked",
            }[verdict]
            raise HTTPException(status_code=403, detail={"code": code})
    try:
        runtime.confirmations.decide(
            payload.confirmation_id, approved=payload.approved, now=runtime.clock()
        )
    except ConfirmationError:
        raise HTTPException(
            status_code=409, detail={"code": "confirmation_not_pending"}
        ) from None
    runtime.activity.add(
        "permission",
        "Confirmation answered",
        "approved" if payload.approved else "denied",
    )
    worker = getattr(runtime, "improvement_worker", None)
    if not payload.approved and worker is not None:
        worker.declined(payload.confirmation_id)  # puts the file back
    return DecisionResponse(
        status="approved" if payload.approved else "denied",
        confirmation_id=payload.confirmation_id,
    )


# ----------------------------------------------------------------- voice


def language_allowed(
    runtime: DesktopRuntime, decision: LanguageDecision
) -> frozenset[str]:
    """Languages a reply may be written in for this turn (trusted state)."""

    extra = {decision.temporary_language} if decision.temporary_language else set()
    return runtime.language.lock.allowed() | extra


@router.post("/voice/conversation/end", response_model=OperationResult)
def end_voice_conversation(
    payload: VoiceConversationEndRequest, runtime: DesktopRuntime = _runtime
) -> OperationResult:
    """Erase only this installation's temporary text context; grants nothing."""
    runtime.voice_conversations.end(runtime.principal, payload.conversation_id)
    # Sleep ends only the voice session: the thread, its checkpoint, owner
    # Memory and preferences all stay (continuity across wake).
    continuity = getattr(runtime, "continuity", None)
    if continuity is not None and payload.thread_id:
        with contextlib.suppress(Exception):
            continuity.checkpoint(payload.thread_id, "sleep")
    # A temporary extra language lasts only for the conversation.
    runtime.language.lock.begin_conversation()
    return OperationResult(status="ok")


@router.post("/voice/utterance", response_model=VoiceResponse)
def voice_utterance(
    payload: VoiceUtteranceRequest, runtime: DesktopRuntime = _runtime
) -> VoiceResponse:
    """One explicit recording.

    With owner voice identity configured the speaker is classified FIRST
    (owner / guest / blocked) — before any transcription — so a non-owner's
    speech is never turned into text for the agent while Sam is owner-only.
    The classification is an authentication signal only: it grants nothing.
    Then: Phase 9 gateway -> (if the transcript is eligible) exactly one
    AgentCore call, in the language the language policy chose. Secret-looking
    transcripts are withheld by the gateway and never forwarded.
    """

    context_generation = runtime.voice_conversations.generation()
    contextual_agent: ContextualVoiceAgent | None = None
    stream_id: str | None = None
    if runtime.voice_gateway is None:
        runtime.voice_conversations.end(runtime.principal)
        return VoiceResponse(
            status="not_configured",
            reason_code="not_configured",
            message=_message("not_configured"),
        )
    identity = runtime.identity
    bypass = identity_bypass_applies(runtime)
    if identity is None and not bypass:
        runtime.voice_conversations.end(runtime.principal)
        # Owner voice identity is unavailable: voice input fails closed. There
        # is deliberately NO fallback to an un-verified owner voice session.
        # Text chat is a separate, authenticated path and is unaffected.
        runtime.activity.add("voice", "Voice blocked", "identity_not_configured")
        return VoiceResponse(
            status="denied",
            reason_code="identity_not_configured",
            message=_message("identity_not_configured"),
        )
    audio = _decode(payload.audio_base64)
    if audio is None or not audio:
        runtime.voice_conversations.end(runtime.principal)
        return VoiceResponse(
            status="rejected",
            reason_code="malformed_audio",
            message=_message("malformed_audio"),
        )
    preference = LanguagePreference(payload.language)
    boundary: VoiceAgentBoundary | None
    principal = runtime.principal
    session_id: str | None
    speaker: Literal["owner", "guest"] | None = None
    speaker_result: str | None = None
    guest_context = None
    if bypass:
        # DEVELOPMENT VOICE TEST MODE: the owner speaker decision is skipped
        # for this ordinary turn (visibly; see sam.desktop.voice_mode). The
        # PermissionEngine, the gateway and the tool-less agent are unchanged,
        # and an unverified voice can never satisfy a confirmation (below).
        runtime.activity.add("voice", "Voice turn", "development_identity_bypass")
        speaker_class = SpeakerClass.OWNER
        speaker_result = "development_bypass"
        decision = None
    else:
        assert identity is not None
        decision = identity.decide(
            AudioInput(content=audio, declared_format=AudioFormat.WAV_PCM16)
        )
        speaker_class = decision.speaker_class
        speaker_result = decision.result.value
    if decision is not None and decision.speaker_class is SpeakerClass.BLOCKED:
        runtime.voice_conversations.end(runtime.principal)
        runtime.activity.add("voice", "Speaker blocked", decision.reason_code)
        # Say WHY (safely): a missing profile is a setup step, not a failed
        # identity check. Never a score, threshold or embedding.
        blocked = _BLOCKED_REASON.get(
            decision.reason_code, "voice_identity_unavailable"
        )
        return VoiceResponse(
            status="denied",
            reason_code=blocked,
            message=_message(blocked),
            speaker_result=speaker_result,
            verification_reason=decision.reason_code,
        )
    if speaker_class is SpeakerClass.GUEST:
        assert identity is not None
        runtime.voice_conversations.end(runtime.principal)
        guest_context = identity.guest_voice()
        if guest_context is None:
            return VoiceResponse(
                status="denied",
                reason_code="guest_session_invalid",
                message=_message("guest_session_invalid"),
                speaker_result=speaker_result,
            )
        boundary = guest_context.boundary_factory(preference)
        principal = guest_context.principal
        session_id = guest_context.session_id
        speaker = "guest"
    else:
        # A context handle never substitutes for the speaker decision above.
        # The gateway must additionally accept this transcript before the
        # wrapper can read prior text or make a model call.
        stream_id = runtime.voice_streams.begin(payload.stream_id)
        contextual_agent = ContextualVoiceAgent(
            runtime.agent,
            runtime.voice_conversations,
            principal,
            payload.conversation_id,
            context_generation,
            grounder=lambda question: ground_for(runtime, question),
            style=VOICE_STYLE,
            commands=lambda text, lang: _owner_command(
                runtime, text, lang, stream_id or "voice"
            ),
            personalizer=lambda text, history: _voice_personal(
                runtime, text, history, payload.thread_id, not history
            ),
            learner=lambda text: _learn(runtime, text, "voice"),
            recorder=lambda text, reply, lang: _record(
                runtime, payload.thread_id, text, reply, "voice", lang
            ),
            stream=(
                (lambda lang: runtime.voice_streams.writer(stream_id, lang))
                if stream_id is not None
                else None
            ),
            # The decided response language is en/fa, or a language the
            # owner explicitly asked for this turn (policy-decided, trusted).
            language_guard=lambda text, decided: reply_violation(
                text,
                runtime.language.lock.allowed() | ({decided} if decided else set()),
            ),
        )
        if payload.conversation_id is None:
            # A new conversation: back to English/Persian (the last owner
            # language still guides an ambiguous first utterance).
            runtime.language.lock.begin_conversation()
        boundary = runtime.voice_boundary_for(preference, agent=contextual_agent)
        session_id = runtime.voice_session()
        speaker = "owner"
    if boundary is None or session_id is None:
        runtime.voice_conversations.end(runtime.principal)
        return VoiceResponse(
            status="denied",
            reason_code="permission_denied",
            message=_message("permission_denied"),
        )
    # This preference selects the answer language, not the language spoken.
    # Even an English-only answer preference must understand Persian input.
    with language_hint_scope(None):
        outcome = boundary.handle_voice(
            VoiceProcessingRequest(
                principal=principal,
                session_id=session_id,
                audio=AudioInput(content=audio, declared_format=AudioFormat.WAV_PCM16),
            ),
            # A guest can never satisfy a confirmation, and neither can a
            # voice whose identity was not verified (development bypass).
            confirmation_id=None
            if guest_context is not None or bypass
            else payload.confirmation_id,
            hold=is_stop_phrase if payload.hands_free else None,
        )
    if outcome.held:
        runtime.voice_conversations.end(runtime.principal)
        # A hands-free stop phrase: the conversation ends and nothing is sent
        # to the agent (no model call, no transcript returned).
        runtime.activity.add("voice", "Conversation ended", "ok")
        return VoiceResponse(
            status="ok",
            reason_code="conversation_ended",
            message=_message("conversation_ended"),
            speaker=speaker,
            speaker_result=speaker_result,
        )
    voice = outcome.voice
    if guest_context is None and voice.error_category is not None:
        if voice.error_category.value in ("session_error", "session_limit"):
            runtime.reset_voice_session()
    runtime.activity.add("voice", "Voice processed", voice.status.value)
    if speaker == "owner" and outcome.forwarded_to_agent:
        runtime.activity.add("voice", "Owner voice reached AgentCore", "forwarded")
    permission = voice.permission_outcome.value if voice.permission_outcome else None
    reason = voice.error_category.value if voice.error_category else None
    if contextual_agent is not None and contextual_agent.error_code is not None:
        return VoiceResponse(
            status="rejected",
            reason_code=contextual_agent.error_code,
            message=_message(contextual_agent.error_code),
            speaker=speaker,
            speaker_result=speaker_result,
        )
    if voice.status is VoiceProcessingStatus.SUCCEEDED:
        decision_lang = runtime.language.resolve(
            preference,
            voice.transcript or "",
            stt_language=voice.language,
            allow_explicit=speaker == "owner",
        )
        if speaker == "owner" and outcome.forwarded_to_agent:
            runtime.language.commit(decision_lang)
        if identity is not None and decision_lang.user_language is not None:
            identity.audit.record(
                "language_detected", "ok", decision_lang.user_language
            )
        if guest_context is not None and identity is not None:
            identity.guests.remember_turn("user", voice.transcript or "")
            if outcome.agent_message:
                identity.guests.remember_turn("sam", outcome.agent_message)
        if outcome.agent_error:
            notice_language: LanguageCode = (
                "fa" if decision_lang.response_language == "fa" else "en"
            )
            notice = (
                (
                    "الان نمی‌توانم به مدل زبانی‌ام وصل شوم."
                    if notice_language == "fa"
                    else "I can't reach my language model right now."
                )
                if not runtime.agent_configured
                else (
                    "نتوانستم این درخواست را کامل کنم."
                    if notice_language == "fa"
                    else "I couldn't complete that request."
                )
            )
            spoken_error = (
                runtime.sam_speech.queue(notice, notice_language)
                if speaker == "owner"
                else None
            )
            return VoiceResponse(
                status="failed",
                reason_code="agent_error",
                message=_message("agent_error"),
                transcript=voice.transcript,
                forwarded_to_agent=True,
                speaker=speaker,
                speaker_result=speaker_result,
                language=decision_lang.response_language,
                direction=decision_lang.direction,
                speech_id=spoken_error.speech_id if spoken_error else None,
                speech_reason=spoken_error.reason_code if spoken_error else None,
            )
        streamed = (
            contextual_agent is not None
            and contextual_agent.streamed
            and stream_id is not None
        )
        reply_text = (
            strip_citation_tags(outcome.agent_message) or outcome.agent_message
            if outcome.agent_message
            else None
        )
        spoken = (
            runtime.sam_speech.queue(
                spoken_text(outcome.agent_message) or outcome.agent_message,
                decision_lang.response_language,
            )
            if speaker == "owner" and outcome.agent_message and not streamed
            else None
        )
        citations = contextual_agent.citations if contextual_agent else ()
        voice_apps = getattr(runtime, "app_commands", None)
        if voice_apps is not None and voice_apps.handled(voice.utterance_id):
            citations = ()
        if citations:
            runtime.activity.add("knowledge", "Answer grounded in Knowledge", "cited")
        app_commands = getattr(runtime, "app_commands", None)
        app_pending = (
            app_commands.take_confirmation(voice.utterance_id)
            if app_commands is not None and speaker == "owner"
            else None
        )
        return VoiceResponse(
            # An app set to CONFIRM REQUIRED: the owner answers the standard
            # dialog by hand (a voice can never satisfy a confirmation).
            challenge=_challenge(runtime, app_pending) if app_pending else None,
            status="ok",
            speech_id=spoken.speech_id if spoken else None,
            speech_reason=spoken.reason_code if spoken else None,
            speech_stream=stream_id if streamed else None,
            citations=_citations(citations),
            transcript=voice.transcript,
            forwarded_to_agent=outcome.forwarded_to_agent,
            reply=reply_text,
            speaker=speaker,
            speaker_result=speaker_result,
            language=decision_lang.response_language,
            direction=decision_lang.direction,
            conversation_id=contextual_agent.conversation_id
            if contextual_agent
            else None,
        )
    if voice.status is not VoiceProcessingStatus.CONFIRMATION_REQUIRED:
        runtime.voice_conversations.end(runtime.principal)
    base = _result(
        runtime,
        permission=permission,
        ok=False,
        reason=reason,
        confirmation_id=voice.confirmation_id,
        reference=voice.utterance_id,
    )
    return VoiceResponse(
        **base.model_dump(), speaker=speaker, speaker_result=speaker_result
    )


_BLOCKED_REASON = {
    "not_enrolled": "voice_not_enrolled",
    "profile_unreadable": "profile_load_failed",
    "profile_schema_mismatch": "profile_schema_mismatch",
    "model_mismatch": "profile_model_mismatch",
    "speaker_mismatch": "speaker_not_recognized",
    "audio_invalid": "malformed_audio",
    "audio_too_short": "voice_not_heard",
    "audio_too_quiet": "audio_too_quiet",
    "audio_clipped": "audio_clipped",
}

WAKE_TIMEOUT_SECONDS = 10.0


def _voice_activation(runtime: DesktopRuntime) -> Literal["on", "off", "unavailable"]:
    if runtime.wake_transcriber is None:
        return "unavailable"
    if runtime.identity is None and runtime.voice_identity_mode != "development_bypass":
        return "unavailable"
    return "on" if runtime.owner_settings.voice_activation() else "off"


@router.post("/voice/stream", response_model=VoiceStreamResponse)
def voice_stream(
    payload: VoiceStreamRequest, runtime: DesktopRuntime = _owner_runtime
) -> VoiceStreamResponse:
    """Speech tickets queued so far for one streamed owner turn (ids only)."""

    ids, done, known = runtime.voice_streams.poll(payload.stream_id, payload.after)
    return VoiceStreamResponse(
        status="ok" if known else "rejected",
        reason_code=None if known else "stream_unknown",
        speech_ids=ids,
        done=done,
    )


@router.post("/voice/wake", response_model=VoiceWakeResponse)
def voice_wake(
    payload: VoiceWakeRequest, runtime: DesktopRuntime = _runtime
) -> VoiceWakeResponse:
    """Was this short speech segment Sam's name? LOCAL recognizer only.

    The recognized text is used for this one comparison and dropped: it is
    never returned, logged, audited, stored, or given to the agent or any
    provider. Waking grants nothing (the next turn is still identity-checked
    and every action is still authorized). Bounded by a rate limit."""

    if _voice_activation(runtime) != "on" or runtime.wake_transcriber is None:
        return VoiceWakeResponse(
            status="denied",
            reason_code="voice_activation_off",
            message=_message("voice_activation_off"),
        )
    audio = _decode(payload.audio_base64)
    if not audio:
        return VoiceWakeResponse(
            status="rejected",
            reason_code="malformed_audio",
            message=_message("malformed_audio"),
        )
    try:
        validated = validate_audio(
            AudioInput(content=audio, declared_format=AudioFormat.WAV_PCM16)
        )
    except Exception:
        return VoiceWakeResponse(
            status="rejected",
            reason_code="malformed_audio",
            message=_message("malformed_audio"),
        )
    seconds = validated.metadata.duration_seconds
    if seconds < MIN_WAKE_SECONDS or seconds > MAX_WAKE_SECONDS:
        return VoiceWakeResponse(status="ok")  # not a wake candidate
    if not runtime.wake_limiter.allow():
        return VoiceWakeResponse(
            status="rejected",
            reason_code="rate_limited",
            message=_message("rate_limited"),
        )
    try:
        raw = runtime.wake_transcriber.transcribe(
            TranscriptionRequest(
                session_id="wake",
                utterance_id=uuid4().hex,
                audio=validated,
                language_hint=None,
            ),
            timeout_seconds=WAKE_TIMEOUT_SECONDS,
        )
        text = raw.get("text") if isinstance(raw, dict) else raw
        match = detect_wake(text if isinstance(text, str) else "")
    except Exception:
        return VoiceWakeResponse(
            status="failed",
            reason_code="wake_recognizer_unavailable",
            message=_message("wake_recognizer_unavailable"),
        )
    # Wake detection is not an identity decision. Never greet or enter the
    # owner conversation until THIS recording passes local speaker recognition.
    if not match.wake:
        return VoiceWakeResponse(status="ok")
    bypass = identity_bypass_applies(runtime)
    if bypass:
        # DEVELOPMENT VOICE TEST MODE: never verify identity from the short
        # wake clip. The greeting is fixed text (no model call) and waking
        # grants nothing.
        decision = None
    else:
        assert runtime.identity is not None
        decision = runtime.identity.decide(
            AudioInput(content=audio, declared_format=AudioFormat.WAV_PCM16)
        )
    if decision is not None and decision.speaker_class is not SpeakerClass.OWNER:
        reason = _BLOCKED_REASON.get(decision.reason_code, "voice_identity_unavailable")
        if decision.speaker_class is SpeakerClass.GUEST:
            reason = "guest_not_allowed"
        runtime.activity.add("voice", "Wake owner check blocked", decision.reason_code)
        return VoiceWakeResponse(
            status="denied", wake=True, reason_code=reason, message=_message(reason)
        )
    from sam.desktop.speech import GREETING

    # A Persian wake is acknowledged in Persian. A bare Latin name follows
    # the active conversation language supplied as a presentation preference.
    # Language lock: the acknowledgement is only ever English or Persian.
    current = runtime.language.lock.state().current
    language: LanguageCode = (
        "fa"
        if isinstance(text, str) and "سام" in text
        else (
            payload.language
            if payload.language in ("en", "fa")
            else (current if current in ("en", "fa") else "en")
        )
    )
    greeting = GREETING.get(language)
    spoken = runtime.sam_speech.queue(greeting, language) if greeting else None
    runtime.activity.add(
        "voice",
        "Wake recognized",
        "development_identity_bypass" if bypass else "owner_verified",
    )
    return VoiceWakeResponse(
        status="ok",
        wake=True,
        followed=match.followed,
        owner_verified=not bypass,
        identity_mode=runtime.voice_identity_mode,
        speech_id=spoken.speech_id if spoken else None,
        speech_reason=spoken.reason_code if spoken else "speech_language_unavailable",
        language=language,
    )


@router.post("/voice/activation", response_model=VoiceActivationResponse)
def voice_activation(
    payload: VoiceActivationRequest, runtime: DesktopRuntime = _owner_runtime
) -> VoiceActivationResponse:
    """The owner-only switch for hands-free wake-word listening. Guest Mode is
    refused before this body is read; no model, tool or remote content can
    reach this route. Turning it on grants no permission."""

    if _voice_activation(runtime) == "unavailable":
        return VoiceActivationResponse(
            status="not_configured",
            reason_code="not_configured",
            message=_message("not_configured"),
        )
    runtime.owner_settings.set_voice_activation(payload.enabled)
    if not payload.enabled:
        runtime.voice_conversations.end(runtime.principal)
    if payload.enabled:
        runtime.warm_wake_recognizer()
    runtime.activity.add(
        "voice",
        "Voice activation on" if payload.enabled else "Voice activation off",
        "ok",
    )
    return VoiceActivationResponse(
        status="ok", voice_activation=_voice_activation(runtime)
    )


# ------------------------------------------------------------------- tts


@router.post("/tts/speak", response_model=SpeakResponse)
def tts_speak(
    payload: SpeakRequest, runtime: DesktopRuntime = _owner_runtime
) -> SpeakResponse:
    """One explicit read-aloud request. The UI supplies text and a profile id
    from the list ``/status`` advertised — nothing that selects an endpoint,
    model, voice reference, key, timeout, or scope."""

    if runtime.speech_boundary is None:
        return SpeakResponse(
            status="not_configured",
            reason_code="not_configured",
            message=_message("not_configured"),
        )
    if payload.language is not None:
        supported = runtime.speech_profile_languages.get(payload.voice_profile)
        if supported is None or payload.language not in supported:
            # Text-only: no provider call, no substitute voice, no fallback.
            runtime.activity.add(
                "speech", "Speech unavailable for language", "text_only"
            )
            return SpeakResponse(
                status="rejected",
                reason_code="language_unsupported",
                message=_message("language_unsupported"),
            )
    result = runtime.speech_boundary.speak(
        SpeechProposal(text=payload.text, voice_profile=payload.voice_profile),
        principal=runtime.principal,
        confirmation_id=payload.confirmation_id,
    )
    runtime.activity.add("speech", "Speech generation", result.status.value)
    if result.status is TTSStatus.SUCCEEDED and result.audio is not None:
        return SpeakResponse(
            status="ok",
            reference_id=result.synthesis_id,
            audio_base64=base64.b64encode(result.audio.audio_bytes).decode("ascii"),
            audio_format=result.audio.format.value,
            byte_length=result.audio.byte_length,
        )
    permission = result.permission_outcome.value if result.permission_outcome else None
    reason = result.error_category.value if result.error_category else None
    base = _result(
        runtime,
        permission=permission,
        ok=False,
        reason=reason,
        confirmation_id=result.confirmation_id,
        reference=result.synthesis_id,
    )
    return SpeakResponse(**base.model_dump())


__all__: list[Any] = ["router"]
