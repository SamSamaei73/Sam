"""The live Capability Catalog for the desktop runtime: each entry is probed
from the running configuration (settings, installed runtimes, grants)."""

from __future__ import annotations

from typing import Any

from sam.improvement.catalog import CapabilityCatalog, CapabilitySpec, CapState, fixed

A, P, N, U = (
    CapState.AVAILABLE,
    CapState.PARTIAL,
    CapState.NEEDS_CONFIGURATION,
    CapState.UNAVAILABLE,
)


def capability_catalog(runtime: Any) -> CapabilityCatalog:
    choice = runtime.owner_settings.choice

    def conversation() -> tuple[CapState, str]:
        if runtime.agent_configured:
            return (
                A,
                f"Language model ready (routing: {choice('model.routing_mode') or 'auto'}).",
            )
        return N, "Add a model provider or install a local model in Local AI."

    def local_ai() -> tuple[CapState, str]:
        if getattr(runtime, "local_ai", None) is None:
            return U, "Local AI isn't part of this build."
        return A, "On-device models via Sam's local runtime (127.0.0.1 only)."

    def reflection() -> tuple[CapState, str]:
        if choice("memory.personal_reflection") == "on":
            return A, "Personal Reflection Memory is on."
        return N, "Turn on Personal Reflection Memory in Memory & Personalization."

    def apps() -> tuple[CapState, str]:
        if getattr(runtime, "app_control", None) is None:
            return U, "App control isn't part of this build."
        if choice("apps.control") == "on":
            return A, "Only inside apps you allowed; typing asks first."
        return N, "Choose Balanced or Power User in Access & Permissions → Applications."

    def spotify() -> tuple[CapState, str]:
        router = getattr(runtime, "app_commands", None)
        registry = getattr(router, "registry", None)
        if registry is None:
            return U, "Spotify control isn't part of this build."
        playback = registry.status("spotify.playback")
        specific = registry.status("spotify.play_specific")
        if specific.available:
            return A, "Play, pause, skip, search and play a song, verified."
        if playback.available:
            return (
                P,
                "Play, pause and skip work; searching needs Accessibility permission.",
            )
        if playback.reason == "not_installed":
            return U, "Spotify isn't installed."
        return N, "Allow Spotify in Access & Permissions."

    def research() -> tuple[CapState, str]:
        if getattr(runtime, "research", None) is None:
            return U, "Web research isn't part of this build."
        from sam.desktop.runtime import research_unavailable

        reason = research_unavailable(runtime)
        if reason == "offline_only":
            return N, "Off in Offline Only mode."
        if reason == "owner_disabled":
            return N, "Blocked. Allow web research in Access & Permissions."
        return A, "Searches and reads several public sources, with dated links."

    def images() -> tuple[CapState, str]:
        service = getattr(runtime, "images", None)
        if service is None:
            return U, "On-device image generation isn't part of this build."
        reason = service.availability()
        if reason is None:
            return A, "Local Creative Mode, on device."
        if reason == "creative_mode_off":
            return N, "Turn on Local Creative Mode in Create."
        return N, "Install the on-device image model in Create."

    specs = [
        CapabilitySpec(
            "conversation",
            "Conversation",
            "models",
            conversation,
            ("chat", "answer", "model"),
        ),
        CapabilitySpec(
            "local_ai",
            "Local AI",
            "local_ai",
            local_ai,
            ("local", "offline", "qwen", "llama", "ollama"),
        ),
        CapabilitySpec(
            "memory",
            "Personal memory",
            "memory",
            fixed(A, "Learns and recalls owner context locally."),
            ("memory", "remember", "recall", "forget"),
        ),
        CapabilitySpec(
            "reflection_memory",
            "Personal Reflection Memory",
            "memory",
            reflection,
            ("reflection", "personal"),
        ),
        CapabilitySpec(
            "knowledge",
            "Knowledge Library",
            "knowledge",
            fixed(A, "Answers from documents you added."),
            ("document", "documents", "library", "knowledge", "pdf"),
        ),
        CapabilitySpec(
            "app_control",
            "Mac app control",
            "cdi",
            apps,
            (
                "app",
                "apps",
                "mouse",
                "keyboard",
                "click",
                "type",
                "window",
                "spotify",
                "music",
            ),
        ),
        CapabilitySpec(
            "spotify_control",
            "Spotify: search and play",
            "cdi",
            spotify,
            ("spotify", "playback", "song", "playlist", "album", "soundtrack"),
        ),
        CapabilitySpec(
            "web_research",
            "Live web research",
            "research",
            research,
            ("web", "internet", "research", "search", "news", "online", "latest"),
        ),
        CapabilitySpec(
            "image_generation",
            "On-device images",
            "imagegen",
            images,
            ("image", "images", "picture", "draw"),
        ),
        CapabilitySpec(
            "voice",
            "Voice conversation",
            "voice",
            fixed(
                P, "English and Persian speech; quality depends on the selected voice."
            ),
            ("voice", "speech", "tts", "speak", "pronunciation", "accent"),
        ),
        CapabilitySpec(
            "coding_agent",
            "Coding Agent",
            "coding",
            fixed(
                P,
                "Bounded foundation: inspect, bounded edits, allowlisted tests; no commit or push.",
            ),
            (
                "code",
                "coding",
                "bug",
                "refactor",
                "test",
                "tests",
                "loading-state",
                "fixture",
            ),
        ),
        CapabilitySpec(
            "self_improvement",
            "Self-improvement workflow",
            "improvement",
            fixed(
                P,
                "Proposals and gated workflow; implementation runs through the development workflow.",
            ),
            ("improve", "improvement", "yourself"),
        ),
        CapabilitySpec(
            "career",
            "Career",
            "career",
            fixed(A, "Drafting; submitting or sending always needs your confirmation."),
            ("career", "job", "cv", "resume", "application"),
        ),
        CapabilitySpec(
            "web_research",
            "Web research",
            "research",
            fixed(U, "Sam doesn't browse the web yet."),
            ("web", "browse", "internet", "search online", "research"),
        ),
        CapabilitySpec(
            "calendar",
            "Calendar",
            "calendar",
            fixed(U, "No calendar connection yet."),
            ("calendar", "appointment", "meeting", "schedule"),
        ),
        CapabilitySpec(
            "email",
            "Email",
            "email",
            fixed(U, "Sam can't read or send email."),
            ("email", "mail", "inbox"),
        ),
    ]
    return CapabilityCatalog(specs)


__all__ = ["capability_catalog"]
