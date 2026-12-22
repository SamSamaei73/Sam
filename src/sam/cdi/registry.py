"""CDI CapabilityRegistry and the trusted manifest models see each turn.

A capability is listed as available only when CDI can really execute it on
this Mac right now: the integration exists, the owner allowed it, and the OS
permission it needs is granted. Models learn what Sam can do from
``manifest()`` (no credentials, no paths, no secrets); they can only
PROPOSE, never grant. PermissionEngine still decides every action.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass

# Stable capability names (the model-facing vocabulary).
APP_OPEN = "app.open"
APP_ACTIVATE = "app.activate"
FOLDER_OPEN = "folder.open"
FILE_OPEN = "file.open"
BROWSER_NAVIGATE = "browser.navigate"
MEDIA_PLAYBACK = "spotify.playback"
MEDIA_SPECIFIC = "spotify.play_specific"
MOUSE_CLICK = "mouse.click"
SCROLL = "mouse.scroll"
KEYBOARD_TYPE = "keyboard.type"
KEYBOARD_SHORTCUT = "keyboard.shortcut"
WINDOW_INSPECT = "window.inspect"
SCREEN_CAPTURE = "screen.capture_bounded"
WINDOW_MOVE = "window.move"
VIEW_ZOOM = "view.zoom"
IMAGE_OPEN = "local_image.open"
KNOWLEDGE_SEARCH = "knowledge.search"
LOCAL_LLM = "local_llm"
CLOUD_LLM = "cloud_llm"
IMAGE_GENERATE = "local_image.generate"
LOCAL_IMAGE_GENERATION = IMAGE_GENERATE


@dataclass(frozen=True)
class CapabilityStatus:
    name: str
    available: bool
    # Machine reason when unavailable: "not_configured", "os_permission",
    # "owner_disabled", "not_installed", "not_supported".
    reason: str | None = None


Probe = Callable[[], CapabilityStatus]


class CapabilityRegistry:
    def __init__(self) -> None:
        self._probes: dict[str, Probe] = {}

    def register(self, name: str, probe: Probe) -> None:
        self._probes[name] = probe

    def status(self, name: str) -> CapabilityStatus:
        probe = self._probes.get(name)
        if probe is None:
            return CapabilityStatus(name, False, "not_supported")
        try:
            return probe()
        except Exception:
            return CapabilityStatus(name, False, "not_configured")

    def all(self) -> list[CapabilityStatus]:
        return [self.status(name) for name in sorted(self._probes)]

    def available(self) -> list[str]:
        return [s.name for s in self.all() if s.available]


_STATE_TEXT = {"allowed": "allowed", "confirm": "confirm each time", "denied": "denied"}


def _why(status: CapabilityStatus) -> str:
    """The exact missing requirement, so the model can't guess the wrong
    macOS permission."""

    if status.name == "web.research":
        return {
            "offline_only": "off in Offline Only mode",
            "owner_disabled": "blocked by the owner in Permissions",
        }.get(str(status.reason), str(status.reason))
    if status.reason == "os_permission":
        needs = (
            "Screen Recording"
            if status.name == "screen.capture_bounded"
            else "Accessibility"
        )
        return f"os_permission: needs macOS {needs} for Sam"
    return str(status.reason)


def manifest(
    registry: CapabilityRegistry,
    apps: Mapping[str, str],
    places: list[str],
) -> str:
    """Compact, secret-free text: allowed apps with their state, approved
    place NAMES, and the capabilities that can really run now."""

    lines = ["[Sam CDI trusted capability manifest]"]
    if apps:
        lines.append(
            "Applications: "
            + "; ".join(
                f"{name} ({_STATE_TEXT.get(state, state)})"
                for name, state in sorted(apps.items())
            )
        )
    if places:
        lines.append("Approved places: " + ", ".join(sorted(places)))
    statuses = registry.all()
    ready = [s.name for s in statuses if s.available]
    blocked = [f"{s.name} ({_why(s)})" for s in statuses if not s.available]
    lines.append("Available now: " + (", ".join(ready) or "none"))
    if blocked:
        lines.append("Not available: " + ", ".join(blocked))
    lines.append(
        "Sam's trusted runtime performs these when the owner asks directly "
        "(for example 'Open Spotify', 'Pause', 'Scroll down', 'Center this window', "
        "'Create an image of a lighthouse', 'فایندر رو باز کن'). Image generation "
        "is on-device only and needs the owner's Local Creative Mode. "
        "Never claim Sam cannot use the computer or needs Siri. If something "
        "is not available, give the exact reason above (for example 'Spotify "
        "playback isn't connected yet' or 'Sam needs Accessibility permission'). "
        "Never claim an action happened unless the runtime reported it."
    )
    if "web.research" in ready:
        lines.append(
            "Live web research is available: for current information Sam's "
            "runtime searches and reads public web pages itself and gives you "
            "dated [W] sources. Never say you have no internet access."
        )
    return "\n".join(lines)


__all__ = [
    "APP_ACTIVATE",
    "APP_OPEN",
    "BROWSER_NAVIGATE",
    "CLOUD_LLM",
    "FILE_OPEN",
    "FOLDER_OPEN",
    "IMAGE_GENERATE",
    "LOCAL_IMAGE_GENERATION",
    "KEYBOARD_SHORTCUT",
    "KEYBOARD_TYPE",
    "KNOWLEDGE_SEARCH",
    "LOCAL_LLM",
    "MEDIA_PLAYBACK",
    "MEDIA_SPECIFIC",
    "MOUSE_CLICK",
    "SCREEN_CAPTURE",
    "SCROLL",
    "WINDOW_INSPECT",
    "WINDOW_MOVE",
    "VIEW_ZOOM",
    "IMAGE_OPEN",
    "CapabilityRegistry",
    "CapabilityStatus",
    "manifest",
]
