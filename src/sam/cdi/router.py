"""CDI — Control & Decision Interface: the trusted pipeline.

    voice / text
      → DecisionRouter (deterministic intents; model PROPOSALS only for apps)
      → CapabilityRegistry (is it really available here, now?)
      → PermissionBridge → PermissionEngine (the only authority)
      → ActionExecutor (bounded macOS primitives, fixed scripts)
      → ResultVerifier (structured status, never assumed)
      → ActionHistory (one grouped user-facing event) → brief reply

No model output reaches an executor without passing the router's
validation and a PermissionEngine ALLOW. Opening apps/places/URLs is
delegated to the existing ``AppCommandRouter`` (same engine path).
"""

from __future__ import annotations

import functools
import hashlib
import re
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any
from urllib.parse import quote, quote_plus

from sam.apps.commands import AppCommandOutcome, AppCommandRouter
from sam.apps.service import AppActionResult
from sam.cdi import registry as caps
from sam.cdi import tasks
from sam.cdi.registry import CapabilityRegistry, CapabilityStatus
from sam.cdi.spotify import SPOTIFY, SpotifyDesktop
from sam.permissions.models import (
    DecisionOutcome,
    PermissionAction,
    PermissionGrant,
    PermissionRequest,
    PermissionResource,
    PermissionScope,
)

SAM_BUNDLE = "app.sam.desktop"
PREVIEW = "com.apple.Preview"
CONTROL_ORIGIN = "cdi_control"


class ActionStatus(StrEnum):
    SUCCESS = "success"
    FAILED = "failed"
    DENIED = "denied"
    CONFIRM_REQUIRED = "confirm_required"
    NOT_AVAILABLE = "not_available"


_TO_APP_STATUS = {
    ActionStatus.SUCCESS: "ok",
    ActionStatus.FAILED: "failed",
    ActionStatus.DENIED: "denied",
    ActionStatus.CONFIRM_REQUIRED: "confirmation_required",
    ActionStatus.NOT_AVAILABLE: "not_found",
}


@dataclass(frozen=True)
class CdiResult:
    """Safe, structured result metadata (the only thing fed back)."""

    action: str
    status: ActionStatus
    app: str | None = None
    bundle_id: str | None = None
    reason: str | None = None
    confirmation_id: str | None = None
    detail: dict[str, str] = field(default_factory=dict)

    def metadata(self) -> dict[str, str]:
        out = {"action": self.action, "status": self.status.value}
        if self.reason:
            out["reason"] = self.reason
        return out


@dataclass(frozen=True)
class Intent:
    capability: str
    verb: str  # executor verb ("pause", "type", "click", ...)
    argument: str | None = None


# ------------------------------------------------------------------ parsing

_LEAD = re.compile(r"^(?:hey\s+)?(?:sam|سام)[\s,،:!.]+", re.IGNORECASE)
_PLEASE = re.compile(
    r"^(?:please|can you|could you|would you|لطفاً|لطفا)\s+", re.IGNORECASE
)
_TAIL = re.compile(r"[\s.!?؟،,]+$")
# Spoken fillers speech-to-text keeps at the start ("So, play the next song").
_FILLER = re.compile(r"^(?:so|ok(?:ay)?|um+|uh+|and|now|alright|right)[\s,،]+", re.I)
_MEDIA_NOUN = r"(?:the\s+|some\s+|my\s+|your\s+)?(?:music|song|track|playback|spotify)"

_EN: list[tuple[re.Pattern[str], str, str]] = [
    (re.compile(rf"^(?:play|resume|start|unpause)(?:\s+{_MEDIA_NOUN}|\s+(?:something|anything)|\s+some\s+music)?(?:\s+(?:on|in)\s+spotify)?$", re.I), caps.MEDIA_PLAYBACK, "play"),
    (re.compile(rf"^(?:pause|stop)(?:\s+{_MEDIA_NOUN})(?:\s+(?:on|in)\s+spotify)?$|^pause$", re.I), caps.MEDIA_PLAYBACK, "pause"),
    (re.compile(r"^(?:(?:play\s+)?(?:the\s+)?next(?:\s+(?:song|track|music|one))?|skip(?:\s+(?:this\s+)?(?:song|track))?)$", re.I), caps.MEDIA_PLAYBACK, "next"),
    (re.compile(r"^(?:(?:play\s+)?(?:the\s+)?(?:previous|last)\s+(?:song|track|music|one)|previous|go back a (?:song|track))$", re.I), caps.MEDIA_PLAYBACK, "previous"),
    (re.compile(r"^(?:what(?:'s| is)\s+(?:playing|this song)(?:\s+(?:now|on spotify))?|what song is (?:this|playing))$", re.I), caps.MEDIA_PLAYBACK, "now_playing"),
    (re.compile(r"^scroll\s+(?P<arg>down|up)(?:\s+(?:a\s+bit|a\s+little|more|some))?$", re.I), caps.SCROLL, "scroll"),
    (re.compile(r"^type(?:\s+in|\s+out)?[\s:]+(?P<arg>.+)$", re.I | re.S), caps.KEYBOARD_TYPE, "type"),
    (re.compile(r"^(?:click|tap)(?:\s+on)?\s+(?P<arg>.+)$", re.I), caps.MOUSE_CLICK, "click"),
    (re.compile(r"^double[\s-]?click(?:\s+on)?\s+(?P<arg>.+)$", re.I), caps.MOUSE_CLICK, "double_click"),
    (re.compile(r"^right[\s-]?click(?:\s+on)?\s+(?P<arg>.+)$", re.I), caps.MOUSE_CLICK, "right_click"),
    (re.compile(r"^press\s+(?P<arg>(?:(?:cmd|command|shift|ctrl|control|option|alt)\s*\+\s*)*(?:[a-z0-9]|return|enter|escape|tab|space|up|down|left|right))$", re.I), caps.KEYBOARD_SHORTCUT, "shortcut"),
    (re.compile(r"^zoom\s+(?P<arg>in|out)$", re.I), caps.VIEW_ZOOM, "zoom"),
]  # fmt: skip
_WIN = r"(?:this|the|my)\s+window"
# (pattern, op): op None = the matched ``arg`` names the op.
_WINDOW: list[tuple[re.Pattern[str], str | None]] = [
    (re.compile(rf"^(?:center|centre)\s+{_WIN}$|^(?:move|put)\s+{_WIN}\s+(?:to\s+|in\s+)?(?:the\s+)?(?:center|centre|middle)$", re.I), "center"),
    (re.compile(rf"^(?:move|snap|put)\s+{_WIN}\s+(?:to\s+)?(?:the\s+)?(?P<arg>left|right)\s+half(?:\s+of\s+the\s+screen)?$", re.I), None),
    (re.compile(rf"^(?:move|snap|put)\s+{_WIN}\s+(?:to\s+)?(?:the\s+)?(?P<arg>left|right|top|bottom|up|down)(?:\s+(?:side|edge))?$", re.I), None),
    (re.compile(rf"^make\s+{_WIN}\s+(?P<arg>bigger|larger|smaller)$", re.I), None),
    (re.compile(rf"^(?:maximi[sz]e\s+{_WIN}|make\s+{_WIN}\s+(?:fill\s+the\s+screen|full[\s-]?size)|fill\s+the\s+screen\s+with\s+{_WIN})$", re.I), "fill"),
    (re.compile(rf"^resize\s+{_WIN}\s+to\s+(?P<arg>\d{{3,4}}\s*(?:x|by|×)\s*\d{{3,4}})$", re.I), None),
    (re.compile(r"^پنجره(?:\s+(?:رو|را))?\s+(?:وسط|وسط\s+صفحه)\s+(?:بذار|ببر|کن)$"), "center"),
    (re.compile(r"^پنجره(?:\s+(?:رو|را))?\s+(?:ببر|بذار)\s+(?P<arg>چپ|راست|بالا|پایین)$"), None),
    (re.compile(r"^پنجره(?:\s+(?:رو|را))?\s+(?P<arg>بزرگ‌?\s?تر|کوچیک‌?\s?تر|کوچک‌?\s?تر)\s+کن$"), None),
]  # fmt: skip
_WINDOW_WORDS = {
    "left": "left", "right": "right", "top": "up", "up": "up", "bottom": "down",
    "down": "down", "bigger": "bigger", "larger": "bigger", "smaller": "smaller",
    "چپ": "left", "راست": "right", "بالا": "up", "پایین": "down",
}  # fmt: skip
_WINDOW_ANY = re.compile(
    r"^(?:move|resize|snap|center|centre|maximi[sz]e|make)\s+(?:this|the|my)\s+window\b|^پنجره",
    re.I,
)
_IMAGE_NOUN = r"(?:image|picture|photo|illustration|drawing|painting)"
_IMAGE: list[re.Pattern[str]] = [
    re.compile(rf"^(?:create|generate|make|draw|paint|render)\s+(?:me\s+)?(?:an?\s+)?{_IMAGE_NOUN}\s+(?:of|showing|with)\s+(?P<arg>.+)$", re.I | re.S),
    re.compile(rf"^(?:create|generate|make|draw|paint|render)\s+(?:me\s+)?(?:an?\s+)?(?P<arg>.+?)\s+{_IMAGE_NOUN}$", re.I | re.S),
    re.compile(r"^(?:یه|یک)?\s*(?:عکس|تصویر|نقاشی)\s+(?:از\s+)?(?P<arg>.+?)\s+(?:بساز|بکش|درست\s*کن)$", re.S),
]  # fmt: skip
_OPEN_IMAGE = re.compile(
    r"^(?:open|show)\s+(?:it|that|this|the\s+(?:last\s+|new\s+)?(?:image|picture)|that\s+(?:image|picture))\s+in\s+preview$"
    r"|^(?:عکس|تصویر|اون)(?:\s+(?:رو|را))?\s+(?:تو|در)\s+(?:preview|پیش‌?\s?نمایش)\s+باز\s+کن$",
    re.I,
)
_ZOOM_FA = re.compile(
    r"^(?P<arg>بزرگ‌?\s?نمایی|زوم)\s+کن$|^(?P<out>کوچیک‌?\s?نمایی)\s+کن$"
)
_FA: list[tuple[re.Pattern[str], str, str]] = [
    (re.compile(r"^(?:موزیک|آهنگ|موسیقی|اسپاتیفای)(?:\s+(?:رو|را))?\s+(?:پخش|پلی)\s*کن$|^(?:یه\s+)?(?:موزیک|آهنگ)\s+بذار$"), caps.MEDIA_PLAYBACK, "play"),
    (re.compile(r"^(?:موزیک|آهنگ|موسیقی|اسپاتیفای)(?:\s+(?:رو|را))?\s+(?:قطع|متوقف|استپ|پاز)\s*کن$"), caps.MEDIA_PLAYBACK, "pause"),
    (re.compile(r"^آهنگ\s+بعدی(?:\s+(?:رو|را)\s+(?:بذار|پخش\s*کن))?$"), caps.MEDIA_PLAYBACK, "next"),
    (re.compile(r"^آهنگ\s+قبلی(?:\s+(?:رو|را)\s+(?:بذار|پخش\s*کن))?$"), caps.MEDIA_PLAYBACK, "previous"),
    (re.compile(r"^(?:این\s+(?:آهنگ|موزیک)\s+چیه|چی\s+داره\s+پخش\s+می\s?شه)$"), caps.MEDIA_PLAYBACK, "now_playing"),
    (re.compile(r"^(?:اسکرول\s+کن|برو)\s+(?P<arg>پایین|بالا)$"), caps.SCROLL, "scroll"),
    (re.compile(r"^بنویس[\s:]+(?P<arg>.+)$|^(?P<arg2>.+?)\s+(?:رو|را)\s+بنویس$", re.S), caps.KEYBOARD_TYPE, "type"),
    (re.compile(r"^روی\s+(?P<arg>.+?)\s+کلیک\s*کن$"), caps.MOUSE_CLICK, "click"),
]  # fmt: skip
_SPECIFIC = re.compile(
    r"^play\s+(?:me\s+)?(?:my\s+)?(?:the\s+)?(?:song|artist|album|playlist|track\s+)?\s*"
    r"(?P<q>(?!(?:the\s+)?(?:next|previous|last)\b).+?)(?:\s+(?:on|in|from)\s+spotify)?$",
    re.I,
)
_SPECIFIC_FA = re.compile(
    r"^(?P<q>.+?)\s+(?:رو|را)\s+(?:از\s+اسپاتیفای\s+|توی\s+اسپاتیفای\s+)?(?:پخش|پلی)\s*کن$"
)
_SPOTIFY_SEARCH = re.compile(
    r"^(?:search|look\s+up|find)(?:\s+(?P<where2>spotify))?(?:\s+for)?\s+(?P<q>.+?)(?:\s+(?:on|in)\s+(?P<where>spotify))?$",
    re.I,
)
# "Play a game with me", "play devil's advocate": not music.
_NOT_MUSIC = re.compile(
    r"\b(?:game|games|with\s+(?:me|us|you)|chess|cards?|tag|catch|along|pretend|tricks?|"
    r"video|movie|film|youtube|guitar|piano|drums|role[\s-]?play|quiz|trivia|round|match|"
    r"devil'?s\s+advocate|dumb|nice|fair|it\s+safe|a\s+joke|again)\b",
    re.I,
)
_WEBBY = re.compile(r"\b(?:web|google|internet|online|duckduckgo|website|news)\b", re.I)
_COMPOUND = re.compile(
    r"^(?:open|launch)\s+(?P<app>.+?)\s+and\s+(?:then\s+)?(?:open|go\s+to|show(?:\s+me)?)\s+(?P<what>.+)$",
    re.I,
)
_SEARCH = re.compile(
    r"^(?:(?:open|launch)\s+(?:safari|chrome|google chrome|the browser|my browser)\s+and\s+)?"
    r"(?:search(?:\s+the\s+web)?|google|look\s+up)(?:\s+for)?\s+(?P<q>.+)$",
    re.I,
)
_NOT_WEB = re.compile(
    r"\b(?:knowledge|documents?|library|memory|my files|notes)\b|کتابخانه|اسناد", re.I
)
_DESTINATIONS: list[tuple[re.Pattern[str], str, str]] = [
    (re.compile(r"\bgithub\b.*\bpull requests?\b|\bmy pull requests?\b|\bmy prs\b", re.I), "https://github.com/pulls", "GitHub pull requests"),
    (re.compile(r"\bgithub\b.*\bissues\b", re.I), "https://github.com/issues", "GitHub issues"),
    (re.compile(r"\bgithub\b.*\bnotifications\b", re.I), "https://github.com/notifications", "GitHub notifications"),
]  # fmt: skip
_NAV = re.compile(r"^(?:take me to|go to|open|show(?: me)?)\s+(?P<rest>.+)$", re.I)
_TYPE_ALLOWED = re.compile(r"^[^\x00-\x08\x0b-\x1f\x7f]+$")


def clean(text: str) -> str:
    text = _LEAD.sub("", text.strip())
    text = _FILLER.sub("", text)
    text = _LEAD.sub("", text)
    text = _PLEASE.sub("", text)
    return _TAIL.sub("", text).strip()


def _window_intent(said: str) -> Intent | None:
    for pattern, op in _WINDOW:
        match = pattern.match(said)
        if match is None:
            continue
        if op is None:
            arg = match.group("arg")
            if re.fullmatch(r"\d{3,4}\s*(?:x|by|×)\s*\d{3,4}", arg, re.I):
                w, h = re.split(r"\s*(?:x|by|×)\s*", arg, flags=re.I)
                return Intent(caps.WINDOW_MOVE, "window", f"size:{int(w)}x{int(h)}")
            arg = arg.lower().replace("\u200c", "").replace(" ", "")
            if "half" in said.lower():
                return Intent(caps.WINDOW_MOVE, "window", f"{arg}_half")
            if arg.startswith(("بزرگ",)):
                return Intent(caps.WINDOW_MOVE, "window", "bigger")
            if arg.startswith(("کوچیک", "کوچک")):
                return Intent(caps.WINDOW_MOVE, "window", "smaller")
            op = _WINDOW_WORDS.get(arg)
            if op is None:
                return None
        return Intent(caps.WINDOW_MOVE, "window", op)
    if _WINDOW_ANY.match(said):
        return Intent(caps.WINDOW_MOVE, "window", "unknown")
    return None


def parse_intent(text: str) -> Intent | None:
    said = clean(text)
    if not said:
        return None
    window = _window_intent(said)
    if window is not None:
        return window
    if _OPEN_IMAGE.match(said):
        return Intent(caps.IMAGE_OPEN, "open_preview")
    for pattern in _IMAGE:
        match = pattern.match(said)
        if match:
            return Intent(caps.IMAGE_GENERATE, "generate", match.group("arg").strip())
    zoom = _ZOOM_FA.match(said)
    if zoom:
        return Intent(caps.VIEW_ZOOM, "zoom", "out" if zoom.group("out") else "in")
    for pattern, capability, verb in (*_EN, *_FA):
        match = pattern.match(said)
        if match is None:
            continue
        groups = match.groupdict()
        argument = groups.get("arg") or groups.get("arg2")
        return Intent(capability, verb, argument.strip() if argument else None)
    specific = _SPECIFIC.match(said) or _SPECIFIC_FA.match(said)
    if specific:
        query = specific.group("q").strip()
        if query and len(query.split()) <= 10 and not _NOT_MUSIC.search(query):
            return Intent(caps.MEDIA_SPECIFIC, "play_specific", query[:200])
    search = _SPOTIFY_SEARCH.match(said)
    if search and not _WEBBY.search(search.group("q")):
        query = search.group("q").strip()
        if search.group("where") or search.group("where2") or tasks.music_query(query):
            return Intent(caps.MEDIA_SPECIFIC, "search", query[:200])
    return None


# ------------------------------------------------------------------ router


@dataclass
class _Pending:
    run: Callable[[str], CdiResult]
    bundle_id: str | None


class CdiRouter:
    """Same surface as ``AppCommandRouter`` so chat, voice and the
    confirmation endpoint use one trusted path."""

    def __init__(
        self,
        apps: AppCommandRouter,
        *,
        spotify: SpotifyDesktop | None = None,
        input_backend: Any = None,
        locator: Callable[[Any, str], Any] | None = None,
        settings: Callable[[str], str | None] = lambda _key: None,
        registry: CapabilityRegistry | None = None,
        clock: Callable[[], datetime] | None = None,
        images: Any = None,
        signal: Callable[[str, str, str, str], Any] | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.apps = apps
        # Self-improvement: recurring product failures become signals
        # (never a security change; the engine only records proposals).
        self.signal = signal
        self._sleep = sleep
        self._task_app: str | None = None
        self.control = apps.control
        self.spotify = spotify
        self.input = input_backend
        self.locator = locator
        self.settings = settings
        self.registry = registry or CapabilityRegistry()
        self.clock = clock
        self.images = images  # ImageService (Local Creative Mode) or None
        self._pending: OrderedDict[str, _Pending] = OrderedDict()
        self._by_execution: OrderedDict[str, str] = OrderedDict()
        self._handled: OrderedDict[str, bool] = OrderedDict()
        self._seq = 0
        self._register_capabilities()

    # ------------------------------------------------------- owner config

    def control_enabled(self) -> bool:
        return self.settings("apps.control") == "on"

    def power_user(self) -> bool:
        return self.settings("apps.power_user") == "on"

    def sync_grants(self) -> None:
        """COMPUTER grants per owner-allowed app, ONLY when the owner turned
        in-app control on. Mouse and window steps are confirmed each time
        unless the owner chose Power User (or the app itself is
        confirm-each-time). Keyboard is HIGH and always confirmed; password
        fields, destructive shortcuts, control characters and oversized text
        are refused in every mode."""

        grants, principal = self.control.grants, self.control.principal
        now = self.control.clock()
        for grant in grants.list_grants(principal=principal):
            if (
                grant.metadata.get("origin") == CONTROL_ORIGIN
                and grant.revoked_at is None
            ):
                grants.revoke_grant(grant.grant_id, now=now)
        if not self.control_enabled():
            return
        power = self.power_user()
        for bundle_id, state in sorted(self.control.store.states().items()):
            if state not in ("allowed", "confirm") or bundle_id == SAM_BUNDLE:
                continue
            for segment, action, confirm in (
                ("screen", PermissionAction.READ, state == "confirm"),
                ("mouse", PermissionAction.WRITE, state == "confirm" or not power),
                ("window", PermissionAction.WRITE, state == "confirm" or not power),
                # Keyboard is HIGH in the PermissionEngine policy: confirmed
                # every time in every mode (Power User never lifts HIGH).
                ("keyboard", PermissionAction.EXECUTE, True),
            ):
                self._seq += 1
                grants.create_grant(
                    PermissionGrant(
                        grant_id=f"cdi-{self._seq:05d}",
                        principal=principal,
                        resource=PermissionResource.COMPUTER,
                        action=action,
                        scope=PermissionScope(segments=(segment, bundle_id)),
                        always_require_confirmation=confirm,
                        created_at=now,
                        updated_at=now,
                        metadata={"origin": CONTROL_ORIGIN},
                    )
                )

    # ------------------------------------------------- registry + manifest

    def _register_capabilities(self) -> None:
        reg = self.registry

        def apps_ready() -> CapabilityStatus:
            ready = bool(self.control.store.states())
            return CapabilityStatus(
                caps.APP_OPEN, ready, None if ready else "owner_disabled"
            )

        reg.register(caps.APP_OPEN, apps_ready)
        reg.register(
            caps.FOLDER_OPEN,
            lambda: CapabilityStatus(
                caps.FOLDER_OPEN, bool(self.control.store.places())
            ),
        )
        reg.register(
            caps.FILE_OPEN,
            lambda: CapabilityStatus(caps.FILE_OPEN, bool(self.control.store.places())),
        )
        reg.register(
            caps.BROWSER_NAVIGATE,
            lambda: self._app_cap(caps.BROWSER_NAVIGATE, self.apps._browser()),
        )
        reg.register(
            caps.MEDIA_PLAYBACK,
            lambda: self._app_cap(
                caps.MEDIA_PLAYBACK, SPOTIFY if self.spotify else None
            ),
        )
        reg.register(caps.MEDIA_SPECIFIC, self._specific_cap)
        for name in (
            caps.MOUSE_CLICK,
            caps.SCROLL,
            caps.KEYBOARD_TYPE,
            caps.KEYBOARD_SHORTCUT,
        ):
            reg.register(name, functools.partial(self._input_cap, name))
        reg.register(
            caps.SCREEN_CAPTURE,
            lambda: self._input_cap(caps.SCREEN_CAPTURE, screen=True),
        )
        for name in (caps.WINDOW_MOVE, caps.VIEW_ZOOM):
            reg.register(name, functools.partial(self._input_cap, name))
        reg.register(caps.IMAGE_GENERATE, self._image_cap)

    def _specific_cap(self) -> CapabilityStatus:
        """Search/play a specific song: Spotify's search link plus a verified
        press of the result's Play button (Accessibility)."""

        app = self._app_cap(caps.MEDIA_SPECIFIC, SPOTIFY if self.spotify else None)
        if not app.available or self.input is None:
            return app
        granted = self.input.accessibility_granted()
        return CapabilityStatus(
            caps.MEDIA_SPECIFIC, bool(granted), None if granted else "os_permission"
        )

    def _image_cap(self) -> CapabilityStatus:
        if self.images is None:
            return CapabilityStatus(caps.IMAGE_GENERATE, False, "not_supported")
        reason = self.images.availability()
        return CapabilityStatus(
            caps.IMAGE_GENERATE,
            reason is None,
            None
            if reason is None
            else "owner_disabled"
            if reason == "creative_mode_off"
            else "not_installed",
        )

    def _app_cap(self, name: str, bundle: str | None) -> CapabilityStatus:
        if bundle is None or self.control.catalog.get(bundle) is None:
            return CapabilityStatus(name, False, "not_installed")
        state = self.control.store.states().get(bundle)
        if state not in ("allowed", "confirm"):
            return CapabilityStatus(name, False, "owner_disabled")
        return CapabilityStatus(name, True)

    def _input_cap(self, name: str, *, screen: bool = False) -> CapabilityStatus:
        if self.input is None:
            return CapabilityStatus(name, False, "not_supported")
        if not self.control_enabled():
            return CapabilityStatus(name, False, "owner_disabled")
        granted = (
            self.input.screen_capture_granted()
            if screen
            else self.input.accessibility_granted()
        )
        return CapabilityStatus(
            name, bool(granted), None if granted else "os_permission"
        )

    def manifest(self) -> str:
        names = {b: a.name for b, a in self.control.catalog.apps().items()}
        apps = {
            names[b]: s for b, s in self.control.store.states().items() if b in names
        }
        return caps.manifest(self.registry, apps, list(self.control.store.places()))

    # ------------------------------------------------------- the pipeline

    def handle(
        self, text: str, language: str | None = "en", execution_id: str | None = None
    ) -> AppCommandOutcome | None:
        fa = language == "fa"
        steps = tasks.plan(
            clean(text), resolve_app=self.apps._app, parse_intent=parse_intent
        )
        if steps:
            self._task_app = None
            result = self._run_steps(steps, 0, None)
            if (
                result.status is ActionStatus.CONFIRM_REQUIRED
                and execution_id
                and result.confirmation_id
            ):
                _remember(self._by_execution, execution_id, result.confirmation_id)
            return AppCommandOutcome(self._app_result(result), reply(result, fa))
        intent = parse_intent(text)
        if intent is not None and intent.capability == caps.IMAGE_OPEN:
            return self._open_image(language, execution_id)
        if intent is None:
            routed = self._route_open(text, language, execution_id)
            if routed is not None:
                return routed
            return self._verified_open(
                self.apps.handle(text, language, execution_id), fa
            )
        result = self._execute(intent, None)
        if (
            result.status is ActionStatus.CONFIRM_REQUIRED
            and execution_id
            and result.confirmation_id
        ):
            _remember(self._by_execution, execution_id, result.confirmation_id)
        return AppCommandOutcome(self._app_result(result), reply(result, fa))

    def _verified_open(
        self, outcome: AppCommandOutcome | None, fa: bool
    ) -> AppCommandOutcome | None:
        """ "Opened X" only when X is really running (LaunchServices; no
        permission needed), never because ``open`` exited 0."""

        if (
            outcome is None
            or outcome.result.status != "ok"
            or not outcome.result.bundle_id
            or self.input is None
            or not hasattr(self.input, "running")
        ):
            return outcome
        if self._wait_running(outcome.result.bundle_id) is not None:
            return outcome
        app = outcome.result.app_name or "the app"
        failed = AppActionResult(
            "failed", outcome.result.bundle_id, outcome.result.app_name
        )
        return AppCommandOutcome(
            failed, f"{app} باز نشد." if fa else f"{app} didn't open."
        )

    def _wait_running(self, bundle_id: str, seconds: float = 8.0) -> Any:
        if self.input is None or not hasattr(self.input, "running"):
            return None
        deadline = time.monotonic() + seconds
        while True:
            app = self.input.running(bundle_id)
            if app is not None or time.monotonic() >= deadline:
                return app
            self._sleep(0.25)

    # ------------------------------------------------- multi-step tasks

    def _run_steps(
        self, steps: list[tasks.Step], start: int, confirmation_id: str | None
    ) -> CdiResult:
        """OBSERVE -> ACT -> VERIFY, one closed step at a time, each through
        the PermissionEngine; stop at the first failure, block or approval
        (an approval resumes the task from that step)."""

        last: CdiResult | None = None
        for index in range(start, len(steps)):
            cid = confirmation_id if index == start else None
            result = self._step(steps[index], cid)
            if result.status is ActionStatus.CONFIRM_REQUIRED:
                if result.confirmation_id:
                    _remember(
                        self._pending,
                        result.confirmation_id,
                        _Pending(
                            functools.partial(self._resume, steps, index),
                            result.bundle_id,
                        ),
                    )
                return result
            if result.status is not ActionStatus.SUCCESS:
                return result
            last = result
        return last or CdiResult("task", ActionStatus.FAILED, reason="failed")

    def _resume(self, steps: list[tasks.Step], index: int, cid: str) -> CdiResult:
        return self._run_steps(steps, index, cid)

    def _step(self, step: tasks.Step, cid: str | None) -> CdiResult:
        if step.kind == "open":
            return self._open_app(step.argument, cid)
        if step.kind == "wait":
            self._sleep(min(5.0, float(step.argument or 1)))
            return CdiResult("task.wait", ActionStatus.SUCCESS)
        if step.kind == "play_query":
            return self._play_query(step.argument, cid)
        if step.kind == "spotify_search":
            return self._spotify_search(step.argument, cid)
        if step.kind == "web_search":
            return self._web_search(step.argument, cid)
        intent = Intent(step.capability, step.verb, step.argument or None)
        if intent.capability in (caps.MEDIA_PLAYBACK, caps.MEDIA_SPECIFIC):
            return self._execute(intent, cid)
        return self._computer(intent, cid, bundle_hint=self._task_app)

    def _open_app(self, bundle_id: str, cid: str | None) -> CdiResult:
        launched = self.control.launch(bundle_id, None, confirmation_id=cid)
        if launched.status == "confirmation_required":
            return self._confirm(
                "app.open", launched, lambda c: self._open_app(bundle_id, c)
            )
        if launched.status != "ok":
            return CdiResult(
                "app.open",
                ActionStatus.DENIED
                if launched.status == "denied"
                else ActionStatus.FAILED,
                launched.app_name,
                bundle_id,
                "app_not_allowed" if launched.status == "denied" else "failed",
            )
        if self.input is not None and hasattr(self.input, "running"):
            if self._wait_running(bundle_id) is None:
                return CdiResult(
                    "app.open",
                    ActionStatus.FAILED,
                    launched.app_name,
                    bundle_id,
                    "not_opened",
                )
            self._sleep(0.6)  # let its window come up before the next step
        self._task_app = bundle_id
        return CdiResult("app.open", ActionStatus.SUCCESS, launched.app_name, bundle_id)

    def _web_search(self, query: str, cid: str | None) -> CdiResult:
        browser = self.apps._browser()
        if browser is None:
            return CdiResult(
                "browser.search", ActionStatus.NOT_AVAILABLE, reason="no_browser"
            )
        url = f"https://duckduckgo.com/?q={quote_plus(query[:200])}"
        launched = self.control.launch(
            browser, url, target_label=f"search: {query[:60]}", confirmation_id=cid
        )
        if launched.status == "confirmation_required":
            return self._confirm(
                "browser.search", launched, lambda c: self._web_search(query, c)
            )
        if launched.status != "ok":
            return CdiResult(
                "browser.search",
                ActionStatus.DENIED,
                launched.app_name,
                browser,
                "app_not_allowed",
            )
        self._task_app = browser
        return CdiResult(
            "browser.search", ActionStatus.SUCCESS, launched.app_name, browser,
            detail={"query": query[:80]},
        )  # fmt: skip

    # ------------------------------------------------- Spotify search/play

    def _spotify_ready(
        self, action: str, verb: str, cid: str | None, retry: Callable[[str], CdiResult]
    ) -> CdiResult | None:
        if self.spotify is None or self.control.catalog.get(SPOTIFY) is None:
            return CdiResult(
                action, ActionStatus.NOT_AVAILABLE, "Spotify", SPOTIFY, "not_installed"
            )
        decision = self.control.authorize(SPOTIFY, verb, confirmation_id=cid)
        if decision.status == "confirmation_required":
            return self._confirm(action, decision, retry)
        if decision.status != "ok":
            return CdiResult(
                action, ActionStatus.DENIED, "Spotify", SPOTIFY, "app_not_allowed"
            )
        return None

    def _search_link(self, query: str) -> bool:
        uri = "spotify:search:" + quote(query[:200], safe="")
        return bool(self.control.launcher.open(SPOTIFY, uri))

    def _spotify_search(self, query: str, cid: str | None) -> CdiResult:
        action = "spotify.search"
        blocked = self._spotify_ready(
            action, "Search", cid, lambda c: self._spotify_search(query, c)
        )
        if blocked is not None:
            return blocked
        if not self._search_link(query):
            return CdiResult(action, ActionStatus.FAILED, "Spotify", SPOTIFY, "failed")
        app = self._wait_running(SPOTIFY)
        if self.input is not None and hasattr(self.input, "running") and app is None:
            return CdiResult(
                action, ActionStatus.FAILED, "Spotify", SPOTIFY, "not_opened"
            )
        self._task_app = SPOTIFY
        return CdiResult(
            action,
            ActionStatus.SUCCESS,
            "Spotify",
            SPOTIFY,
            detail={"query": query[:80]},
        )

    def _play_query(self, query: str, cid: str | None) -> CdiResult:
        """Search Spotify, press the top result's Play button (structured
        Accessibility action), then VERIFY the player is playing something
        new. Never "Playing" on an exit code."""

        action = "spotify.play_query"
        blocked = self._spotify_ready(
            action, "Play a search result", cid, lambda c: self._play_query(query, c)
        )
        if blocked is not None:
            return blocked
        assert self.spotify is not None
        if self.input is None or not self.input.accessibility_granted():
            self._report(
                "spotify_play_query",
                "Spotify: play a specific song needs Accessibility",
            )
            return CdiResult(
                action,
                ActionStatus.NOT_AVAILABLE,
                "Spotify",
                SPOTIFY,
                "accessibility_required",
            )
        before = self.spotify.run("now_playing")
        if not before.ok and before.reason == "automation_required":
            return CdiResult(
                action,
                ActionStatus.NOT_AVAILABLE,
                "Spotify",
                SPOTIFY,
                "automation_required",
            )
        if not self._search_link(query):
            return CdiResult(action, ActionStatus.FAILED, "Spotify", SPOTIFY, "failed")
        app = self._wait_running(SPOTIFY)
        if app is None:
            return CdiResult(
                action, ActionStatus.FAILED, "Spotify", SPOTIFY, "not_opened"
            )
        self._task_app = SPOTIFY
        pressed = None
        for _ in range(24):  # the results page loads asynchronously (~12 s max)
            self._sleep(0.5)
            try:
                pressed = self.input.ui_press(app.pid, query, play=True)
            except Exception:
                pressed = None
            if pressed:
                break
        if not pressed:
            self._report(
                "spotify_play_query", "Spotify: couldn't find a result to play"
            )
            return CdiResult(
                action, ActionStatus.FAILED, "Spotify", SPOTIFY, "result_not_found"
            )
        after = before
        for _ in range(16):
            self._sleep(0.4)
            after = self.spotify.run("now_playing")
            if (
                after.ok
                and after.state == "playing"
                and (after.track_id != before.track_id or before.state != "playing")
            ):
                detail = {
                    k: v
                    for k, v in (("track", after.track), ("artist", after.artist))
                    if v
                }
                return CdiResult(
                    action, ActionStatus.SUCCESS, "Spotify", SPOTIFY, detail=detail
                )
        self._report(
            "spotify_play_query", "Spotify: pressed Play but playback didn't start"
        )
        return CdiResult(
            action, ActionStatus.FAILED, "Spotify", SPOTIFY, "not_verified"
        )

    def _report(self, key: str, title: str) -> None:
        if self.signal is None:
            return
        try:
            self.signal("tool_failure", "cdi", key, title)
        except Exception:
            return

    def _route_open(
        self, text: str, language: str | None, execution_id: str | None
    ) -> AppCommandOutcome | None:
        said = clean(text)
        nav = _NAV.match(said)
        if nav:
            for pattern, url, label in _DESTINATIONS:
                if pattern.search(nav.group("rest")):
                    return self._open_url(url, label, language, execution_id)
        search = _SEARCH.match(said)
        if search and not _NOT_WEB.search(search.group("q")):
            query = search.group("q").strip()[:200]
            url = f"https://duckduckgo.com/?q={quote_plus(query)}"
            return self._open_url(url, f"search: {query}", language, execution_id)
        compound = _COMPOUND.match(said)
        if compound:
            return self.apps.handle(
                f"Open {compound.group('what')} in {compound.group('app')}",
                language,
                execution_id,
            )
        return None

    def _open_image(
        self, language: str | None, execution_id: str | None
    ) -> AppCommandOutcome:
        """Open Sam's latest generated image in Preview (same app-launch
        PermissionEngine path; the file is in Sam's own media folder)."""

        fa = language == "fa"
        images = self.images
        reason = None
        if images is None:
            reason = "image_unavailable"
        elif images.current is not None and images.current.state == "running":
            reason = "image_in_progress"
        latest = images.latest() if images is not None and reason is None else None
        if reason is None and latest is None:
            reason = "no_image"
        if reason is not None or latest is None:
            result = CdiResult(
                caps.IMAGE_OPEN, ActionStatus.NOT_AVAILABLE, reason=reason
            )
            return AppCommandOutcome(self._app_result(result), reply(result, fa))
        path = images.path(latest.image_id)
        if self.control.catalog.get(PREVIEW) is None or path is None:
            result = CdiResult(
                caps.IMAGE_OPEN,
                ActionStatus.NOT_AVAILABLE,
                "Preview",
                PREVIEW,
                "not_installed",
            )
            return AppCommandOutcome(self._app_result(result), reply(result, fa))
        outcome = self._launch(
            PREVIEW, str(path), "generated image", language, execution_id
        )
        if outcome.result.status != "ok":
            return outcome
        # Verify: an exit code is not proof. With Accessibility, Preview must
        # show a window; without it, say only what is known.
        if self.input is not None and self.input.accessibility_granted():
            if not self.input.has_window(PREVIEW):
                result = CdiResult(
                    caps.IMAGE_OPEN,
                    ActionStatus.FAILED,
                    "Preview",
                    PREVIEW,
                    "not_verified_open",
                )
                return AppCommandOutcome(self._app_result(result), reply(result, fa))
            return outcome
        return AppCommandOutcome(
            outcome.result,
            "تصویر رو برای Preview فرستادم." if fa else "Sent the image to Preview.",
        )

    def _open_url(
        self, url: str, label: str, language: str | None, execution_id: str | None
    ) -> AppCommandOutcome:
        browser = self.apps._browser()
        if browser is None:
            result = CdiResult(
                caps.BROWSER_NAVIGATE, ActionStatus.NOT_AVAILABLE, reason="no_browser"
            )
            return AppCommandOutcome(
                self._app_result(result), reply(result, language == "fa")
            )
        return self._launch(browser, url, label, language, execution_id)

    def _launch(
        self,
        bundle: str,
        target: str,
        label: str,
        language: str | None,
        execution_id: str | None,
    ) -> AppCommandOutcome:
        launched = self.control.launch(bundle, target, target_label=label)
        if launched.status == "confirmation_required" and launched.confirmation_id:
            self.apps._pending[launched.confirmation_id] = (bundle, target, label)
            if execution_id:
                _remember(
                    self.apps._by_execution, execution_id, launched.confirmation_id
                )
        from sam.apps.commands import _message

        return AppCommandOutcome(
            launched, _message(launched.status, launched, language)
        )

    # ------------------------------------------------------ executor

    def _execute(self, intent: Intent, confirmation_id: str | None) -> CdiResult:
        if intent.capability == caps.MEDIA_PLAYBACK:
            return self._media(intent.verb, confirmation_id)
        if intent.capability == caps.MEDIA_SPECIFIC:
            if intent.verb == "search":
                return self._spotify_search(intent.argument or "", confirmation_id)
            return self._play_query(intent.argument or "", confirmation_id)
        if intent.capability == caps.WINDOW_MOVE and intent.argument == "unknown":
            return CdiResult(
                caps.WINDOW_MOVE, ActionStatus.NOT_AVAILABLE, reason="window_phrase"
            )
        if intent.capability == caps.IMAGE_GENERATE:
            return self._image(intent.argument or "")
        return self._computer(intent, confirmation_id)

    def _image(self, prompt: str) -> CdiResult:
        from sam.imagegen.models import ImageGenerationRequest

        action = caps.IMAGE_GENERATE
        if self.images is None:
            return CdiResult(
                action, ActionStatus.NOT_AVAILABLE, reason="image_unavailable"
            )
        width, height = self.images.resolution()
        result = self.images.generate(ImageGenerationRequest(prompt, width, height))
        if result.status == "running":
            return CdiResult(
                action, ActionStatus.SUCCESS,
                detail={"model": result.model or "", "image_id": result.image_id or ""},
            )  # fmt: skip
        status = {
            "not_available": ActionStatus.NOT_AVAILABLE,
            "denied": ActionStatus.DENIED,
        }.get(result.status, ActionStatus.FAILED)
        return CdiResult(action, status, reason=result.reason)

    def _media(self, verb: str, confirmation_id: str | None) -> CdiResult:
        action = f"spotify.{verb}"
        if self.spotify is None or self.control.catalog.get(SPOTIFY) is None:
            return CdiResult(
                action, ActionStatus.NOT_AVAILABLE, "Spotify", SPOTIFY, "not_installed"
            )
        decision = self.control.authorize(
            SPOTIFY, _MEDIA_LABEL[verb], confirmation_id=confirmation_id
        )
        if decision.status == "confirmation_required":
            return self._confirm(action, decision, lambda cid: self._media(verb, cid))
        if decision.status != "ok":
            return CdiResult(
                action, ActionStatus.DENIED, "Spotify", SPOTIFY, "app_not_allowed"
            )
        # Verified: success means the PLAYER STATE changed, not exit code 0.
        outcome = self.spotify.verified(verb)  # type: ignore[arg-type]
        if not outcome.ok:
            status = (
                ActionStatus.NOT_AVAILABLE
                if outcome.reason == "automation_required"
                else ActionStatus.FAILED
            )
            return CdiResult(action, status, "Spotify", SPOTIFY, outcome.reason)
        detail = {
            k: v
            for k, v in (
                ("state", outcome.state),
                ("track", outcome.track),
                ("artist", outcome.artist),
            )
            if v
        }
        return CdiResult(
            action, ActionStatus.SUCCESS, "Spotify", SPOTIFY, detail=detail
        )

    def _computer(
        self,
        intent: Intent,
        confirmation_id: str | None,
        point: Any = None,
        *,
        bundle_hint: str | None = None,
    ) -> CdiResult:
        action = intent.capability
        if self.input is None:
            return CdiResult(action, ActionStatus.NOT_AVAILABLE, reason="not_supported")
        if not self.control_enabled():
            return CdiResult(action, ActionStatus.DENIED, reason="control_off")
        if not self.input.accessibility_granted():
            return CdiResult(
                action, ActionStatus.NOT_AVAILABLE, reason="accessibility_required"
            )
        target = None
        if bundle_hint and hasattr(self.input, "running"):
            target = self.input.running(bundle_hint)
        if target is None:
            target = self.input.target_app(frozenset({SAM_BUNDLE}))
        if target is None:
            return CdiResult(action, ActionStatus.NOT_AVAILABLE, reason="no_target_app")
        app = self.control.catalog.get(target.bundle_id)
        state = self.control.store.states().get(target.bundle_id)
        name = app.name if app else target.bundle_id
        if app is None or state not in ("allowed", "confirm"):
            # Screen/keyboard action outside an owner-allowed app: refused.
            return CdiResult(
                action, ActionStatus.DENIED, name, target.bundle_id, "app_not_allowed"
            )
        verb, argument = intent.verb, intent.argument or ""
        if verb == "type":
            text = argument.strip().strip("\"'“”«»")
            if (
                not text
                or len(text) > 500
                or not _TYPE_ALLOWED.match(text)
                or "\n" in text
            ):
                return CdiResult(
                    action, ActionStatus.DENIED, name, target.bundle_id, "invalid_text"
                )
            argument = text
        if verb == "shortcut":
            parsed = parse_shortcut(argument)
            if parsed is None:
                return CdiResult(
                    action,
                    ActionStatus.DENIED,
                    name,
                    target.bundle_id,
                    "invalid_shortcut",
                )
        if verb == "type" and self._secure_field(target.pid):
            # Never type into a password field: refused before even asking.
            return CdiResult(
                action, ActionStatus.DENIED, name, target.bundle_id, "password_field"
            )
        structured = False
        if verb == "click" and point is None and hasattr(self.input, "ui_has"):
            # Structured first: an Accessibility element this phrase names.
            try:
                structured = bool(self.input.ui_has(target.pid, argument))
            except Exception:
                structured = False
        if (
            verb in ("click", "double_click", "right_click")
            and point is None
            and not structured
        ):
            point_or_result = self._locate(intent, target, name, confirmation_id)
            if isinstance(point_or_result, CdiResult):
                return point_or_result
            point = point_or_result
        segment, perm = _SEGMENT[verb]
        binding = (
            argument
            if verb != "type"
            else "sha256:" + hashlib.sha256(argument.encode()).hexdigest()[:16]
        )
        request = PermissionRequest(
            principal=self.control.principal,
            action=perm,
            resource=PermissionResource.COMPUTER,
            scope=PermissionScope(segments=(segment, target.bundle_id)),
            reason=f"{name}: {_VERB_LABEL[verb]}",
            target=f"{name}: {verb}: {binding}"[:200],
        )
        decision = self.control.engine.evaluate(
            request, confirmation_id=confirmation_id
        )
        if decision.outcome is DecisionOutcome.CONFIRM_REQUIRED:
            record = decision.confirmation
            pending = AppActionResult(
                "confirmation_required", target.bundle_id, name,
                confirmation_id=record.confirmation_id if record else None, action=_VERB_LABEL[verb],
            )  # fmt: skip
            return self._confirm(
                action, pending, lambda cid: self._computer(intent, cid, point)
            )
        if decision.outcome is not DecisionOutcome.ALLOW:
            reason = "confirmation_invalid" if confirmation_id else "not_permitted"
            return CdiResult(
                action, ActionStatus.DENIED, name, target.bundle_id, reason
            )
        if verb == "type" and self._secure_field(target.pid):
            # Checked again right before typing (focus may have moved).
            return CdiResult(
                action, ActionStatus.DENIED, name, target.bundle_id, "password_field"
            )
        before_ui = (
            self._ui_signature(target.pid)
            if verb in ("click", "double_click", "right_click")
            else None
        )
        try:
            self.input.activate(target.bundle_id)
            if structured:
                if not self.input.ui_press(target.pid, argument):
                    return CdiResult(
                        action,
                        ActionStatus.FAILED,
                        name,
                        target.bundle_id,
                        "target_not_found",
                    )
            elif verb == "scroll":
                self.input.scroll(-5 if argument in ("down", "پایین") else 5)
            elif verb == "type":
                self.input.type_text(argument)
            elif verb == "shortcut":
                modifiers, key = parse_shortcut(argument) or ((), "")
                self.input.shortcut(modifiers, key)
            elif verb == "zoom":
                self.input.shortcut(("cmd",), "=" if argument == "in" else "-")
            elif verb == "window":
                failed = self._move_window(target.pid, argument)
                if failed:
                    return CdiResult(
                        action, ActionStatus.FAILED, name, target.bundle_id, failed
                    )
            else:
                count = 2 if verb == "double_click" else 1
                button = "right" if verb == "right_click" else "left"
                self.input.click(point.x, point.y, button=button, count=count)
        except Exception:
            return CdiResult(
                action, ActionStatus.FAILED, name, target.bundle_id, "execution_failed"
            )
        # Verify: the action landed in the app the owner allowed...
        after = self.input.target_app(frozenset({SAM_BUNDLE}))
        if after is None or after.bundle_id != target.bundle_id:
            return CdiResult(
                action, ActionStatus.FAILED, name, target.bundle_id, "focus_changed"
            )
        # ...and did what it claims: typed text is in the focused field; a
        # click changed the window. Never success on an exit code alone.
        if verb == "type" and hasattr(self.input, "focused_text"):
            self._sleep(0.3)
            try:
                shown = self.input.focused_text(target.pid)
            except Exception:
                shown = None
            if shown is not None and argument not in shown:
                return CdiResult(
                    action,
                    ActionStatus.FAILED,
                    name,
                    target.bundle_id,
                    "not_verified_type",
                )
        if before_ui is not None:
            self._sleep(0.5)
            if self._ui_signature(target.pid) == before_ui:
                return CdiResult(
                    action,
                    ActionStatus.FAILED,
                    name,
                    target.bundle_id,
                    "not_verified_click",
                )
        return CdiResult(
            action,
            ActionStatus.SUCCESS,
            name,
            target.bundle_id,
            detail={"verb": verb, "what": argument[:80] if verb != "type" else ""},
        )

    def _secure_field(self, pid: int) -> bool:
        if self.input is None or not hasattr(self.input, "focused_secure"):
            return False
        try:
            return bool(self.input.focused_secure(pid))
        except Exception:
            return True  # unknown focus: fail closed for typing

    def _ui_signature(self, pid: int) -> str | None:
        if self.input is None or not hasattr(self.input, "ui_signature"):
            return None
        try:
            return str(self.input.ui_signature(pid))
        except Exception:
            return None

    def _move_window(self, pid: int, op: str) -> str | None:
        """Plan a clamped frame, apply it, READ IT BACK; None = verified."""

        from sam.cdi.windows import close_enough, plan_frame

        size = None
        if op.startswith("size:"):
            w, h = op[5:].split("x")
            op, size = "size", (int(w), int(h))
        current = self.input.window_frame(pid)
        if current is None:
            return "no_window"
        planned = plan_frame(op, current, self.input.screen_frame(current), size)
        if planned is None:
            return "window_phrase"
        after = self.input.set_window(pid, planned)
        if after is None:
            return "window_refused"
        return None if close_enough(after, planned) else "window_not_moved"

    def _locate(
        self, intent: Intent, target: Any, name: str, confirmation_id: str | None
    ) -> Any:
        action = intent.capability
        if self.locator is None:
            return CdiResult(
                action,
                ActionStatus.NOT_AVAILABLE,
                name,
                target.bundle_id,
                "vision_unavailable",
            )
        if not self.input.screen_capture_granted():
            return CdiResult(
                action,
                ActionStatus.NOT_AVAILABLE,
                name,
                target.bundle_id,
                "screen_recording_required",
            )
        request = PermissionRequest(
            principal=self.control.principal,
            action=PermissionAction.READ,
            resource=PermissionResource.COMPUTER,
            scope=PermissionScope(segments=("screen", target.bundle_id)),
            reason=f"{name}: look at the window",
            target=f"{name}: window",
        )
        decision = self.control.engine.evaluate(request)
        if decision.outcome is not DecisionOutcome.ALLOW:
            return CdiResult(
                action, ActionStatus.DENIED, name, target.bundle_id, "not_permitted"
            )
        self.input.activate(target.bundle_id)
        window = self.input.front_window(target.pid)
        capture = self.input.capture_window(window) if window else None
        if capture is None:
            return CdiResult(
                action, ActionStatus.FAILED, name, target.bundle_id, "capture_failed"
            )
        point = self.locator(capture, intent.argument or "")
        if point is None:
            return CdiResult(
                action,
                ActionStatus.NOT_AVAILABLE,
                name,
                target.bundle_id,
                "target_not_found",
            )
        return point

    # --------------------------------------------------- confirmations

    def _confirm(
        self, action: str, decision: AppActionResult, retry: Callable[[str], CdiResult]
    ) -> CdiResult:
        cid = decision.confirmation_id
        if cid:
            _remember(self._pending, cid, _Pending(retry, decision.bundle_id))
        return CdiResult(
            action, ActionStatus.CONFIRM_REQUIRED, decision.app_name, decision.bundle_id,
            confirmation_id=cid, detail={"label": decision.action or ""},
        )  # fmt: skip

    def confirm(self, confirmation_id: str) -> AppActionResult | None:
        pending = self._pending.get(confirmation_id)
        if pending is None:
            return self.apps.confirm(confirmation_id)
        result = pending.run(confirmation_id)
        if result.status is not ActionStatus.CONFIRM_REQUIRED:
            self._pending.pop(confirmation_id, None)
        return self._app_result(result)

    def pending_bundle(self, confirmation_id: str) -> str | None:
        pending = self._pending.get(confirmation_id)
        return (
            pending.bundle_id if pending else self.apps.pending_bundle(confirmation_id)
        )

    def take_confirmation(self, execution_id: str) -> str | None:
        own = self._by_execution.pop(execution_id, None)
        return own or self.apps.take_confirmation(execution_id)

    def mark_handled(self, execution_id: str) -> None:
        self.apps.mark_handled(execution_id)

    def handled(self, execution_id: str) -> bool:
        return self.apps.handled(execution_id)

    def _app_result(self, result: CdiResult) -> AppActionResult:
        return AppActionResult(
            _TO_APP_STATUS[result.status],  # type: ignore[arg-type]
            result.bundle_id,
            result.app,
            confirmation_id=result.confirmation_id,
            action=_ACTION_LABEL.get(result.action, result.action) if result.status is ActionStatus.SUCCESS
            else result.detail.get("label") or _ACTION_LABEL.get(result.action, result.action),
        )  # fmt: skip


# ------------------------------------------------------------------ tables

_SEGMENT = {
    "scroll": ("mouse", PermissionAction.WRITE),
    "click": ("mouse", PermissionAction.WRITE),
    "double_click": ("mouse", PermissionAction.WRITE),
    "right_click": ("mouse", PermissionAction.WRITE),
    "type": ("keyboard", PermissionAction.EXECUTE),
    "shortcut": ("keyboard", PermissionAction.EXECUTE),
    # Window geometry and view zoom of the allowed app's own window.
    "window": ("window", PermissionAction.WRITE),
    "zoom": ("window", PermissionAction.WRITE),
}
_VERB_LABEL = {
    "scroll": "Scrolled",
    "click": "Clicked",
    "double_click": "Double-clicked",
    "right_click": "Right-clicked",
    "type": "Typed text",
    "shortcut": "Pressed a shortcut",
    "window": "Arranged the window",
    "zoom": "Zoomed",
}
_MEDIA_LABEL = {
    "play": "Started playback",
    "pause": "Paused playback",
    "next": "Next track",
    "previous": "Previous track",
    "now_playing": "Checked what's playing",
}
_ACTION_LABEL = {
    **{f"spotify.{k}": v for k, v in _MEDIA_LABEL.items()},
    caps.SCROLL: "Scrolled",
    caps.MOUSE_CLICK: "Clicked",
    caps.KEYBOARD_TYPE: "Typed text",
    caps.KEYBOARD_SHORTCUT: "Pressed a shortcut",
    caps.MEDIA_SPECIFIC: "Play a specific song",
    caps.WINDOW_MOVE: "Arranged the window",
    caps.VIEW_ZOOM: "Zoomed",
    caps.IMAGE_GENERATE: "Started an image (on device)",
    caps.IMAGE_OPEN: "Open generated image",
}
_MODS = {
    "cmd": "cmd",
    "command": "cmd",
    "shift": "shift",
    "ctrl": "ctrl",
    "control": "ctrl",
    "option": "alt",
    "alt": "alt",
}
_KEYS = {"enter": "return"}


def parse_shortcut(text: str) -> tuple[tuple[str, ...], str] | None:
    from sam.cdi.mac import KEYCODES

    parts = [p.strip().lower() for p in text.split("+") if p.strip()]
    if not parts:
        return None
    *mods, key = parts
    key = _KEYS.get(key, key)
    if key not in KEYCODES or any(m not in _MODS for m in mods):
        return None
    modifiers = tuple(dict.fromkeys(_MODS[m] for m in mods))
    # Quitting apps / closing windows / emptying trash stay out of scope.
    if "cmd" in modifiers and key in ("q", "w", "delete", "backspace"):
        return None
    return modifiers, key


# ------------------------------------------------------------------ replies


def reply(result: CdiResult, fa: bool) -> str:
    """Brief, precise. Never "I can't use computers"."""

    s, r, app = (
        result.status,
        result.reason,
        result.app or ("برنامه" if fa else "the app"),
    )
    if s is ActionStatus.SUCCESS:
        if result.action == "spotify.now_playing":
            d = result.detail
            if d.get("state") == "stopped" or not d.get("track"):
                return "الان چیزی پخش نمی‌شه." if fa else "Nothing's playing right now."
            prefix = (
                "در حال پخش"
                if fa
                else ("Now playing" if d.get("state") == "playing" else "Paused on")
            )
            joiner = " از " if fa else " by "
            return f"{prefix}: {d['track']}{joiner}{d.get('artist', '')}."
        d = result.detail
        if result.action == "spotify.play_query":
            if d.get("track"):
                by = (" از " if fa else " by ") + d["artist"] if d.get("artist") else ""
                return (
                    f"در حال پخش: {d['track']}{by}."
                    if fa
                    else f"Playing {d['track']}{by}."
                )
            return "پخش شد." if fa else "Playing."
        if result.action == "spotify.search":
            q = d.get("query", "")
            return (
                f"«{q}» رو در اسپاتیفای جستجو کردم."
                if fa
                else f"Showing {q} in Spotify."
            )
        if result.action == "browser.search":
            q = d.get("query", "")
            return f"«{q}» رو جستجو کردم." if fa else f"Searched for {q}."
        if result.action == "app.open":
            return f"{app} باز شد." if fa else f"Opened {app}."
        if result.action == caps.IMAGE_GENERATE:
            model = result.detail.get("model") or "the local model"
            return (
                f"دارم روی همین مک با {model} می‌سازمش؛ توی ساختن ← تصویر نشون داده می‌شه."
                if fa
                else f"Creating it on this Mac with {model}. It'll appear in Create → Image."
            )
        return (
            _DONE_FA.get(result.action, "انجام شد.")
            if fa
            else _DONE_EN.get(result.action, "Done.")
        )
    if s is ActionStatus.CONFIRM_REQUIRED:
        label = result.detail.get("label") or ""
        return (
            f"برای این کار در {app} تأیید شما لازمه."
            if fa
            else f"Please approve this first: {app}, {label.lower() or 'this step'}."
        )
    messages = _REASONS_FA if fa else _REASONS_EN
    text = messages.get(r or "", messages["failed"])
    return text.format(app=app)


_DONE_EN = {
    "spotify.play": "Playing.",
    "spotify.pause": "Paused.",
    "spotify.next": "Next track.",
    "spotify.previous": "Previous track.",
    caps.SCROLL: "Scrolled.",
    caps.MOUSE_CLICK: "Clicked.",
    caps.KEYBOARD_TYPE: "Typed.",
    caps.KEYBOARD_SHORTCUT: "Done.",
    caps.WINDOW_MOVE: "Done.",
    caps.VIEW_ZOOM: "Zoomed.",
}
_DONE_FA = {
    "spotify.play": "پخش شد.",
    "spotify.pause": "متوقف شد.",
    "spotify.next": "آهنگ بعدی.",
    "spotify.previous": "آهنگ قبلی.",
    caps.SCROLL: "اسکرول کردم.",
    caps.MOUSE_CLICK: "کلیک کردم.",
    caps.KEYBOARD_TYPE: "نوشتمش.",
    caps.KEYBOARD_SHORTCUT: "انجام شد.",
    caps.WINDOW_MOVE: "پنجره جابه‌جا شد.",
    caps.VIEW_ZOOM: "بزرگنمایی شد.",
}
_REASONS_EN = {
    "not_installed": "{app} isn't installed on this Mac.",
    "app_not_allowed": "{app} isn't allowed. Enable it in Permissions.",
    "automation_required": "macOS needs your OK first: allow Sam to control {app} in Permissions (Automation).",
    "spotify_not_connected": "Playing a specific song isn't set up yet.",
    "not_opened": "{app} didn't open.",
    "result_not_found": "I searched Spotify but couldn't find something to play.",
    "password_field": "That's a password field. I won't type there.",
    "not_verified_type": "I typed it, but the text didn't appear.",
    "not_verified_click": "I clicked it, but nothing changed.",
    "not_supported": "That isn't supported on this Mac.",
    "window_phrase": "I can center the window, move it to an edge or a half, make it bigger or smaller, fill the screen, or resize it to a size like 1200x800.",
    "no_window": "{app} has no window in front to arrange.",
    "window_refused": "{app} didn't let me move its window.",
    "window_not_moved": "{app} kept its window where it was (it may have a fixed size).",
    "not_verified": "Spotify didn't start playing. If nothing is queued, tell me what to play.",
    "creative_mode_off": "Local Creative Mode is off. Turn it on in Create → Image to make images on this Mac.",
    "model_not_installed": "The on-device image model isn't installed yet. You can install it in Create → Image.",
    "prohibited_content": "I won't create that image.",
    "invalid_prompt": "Describe the image in one short paragraph (up to 600 characters).",
    "busy": "I'm still finishing the last image.",
    "image_unavailable": "On-device image generation isn't available in this build.",
    "not_verified_open": "I asked {app} to open it, but no window appeared.",
    "image_in_progress": "The image is still being created. Ask again in a moment.",
    "no_image": "There's no generated image yet. Ask me to create one first.",
    "control_off": "In-app control is off. Turn it on in Permissions.",
    "accessibility_required": "Sam needs Accessibility permission for that. Turn it on in Permissions.",
    "screen_recording_required": "Sam needs Screen Recording permission for that. Turn it on in Permissions.",
    "no_target_app": "I couldn't tell which app you mean. Bring it to the front and ask again.",
    "target_not_found": "I couldn't find that on the screen in {app}.",
    "vision_unavailable": "Finding things on screen needs a local vision model, which isn't running.",
    "invalid_text": "I can only type a single line of plain text (up to 500 characters).",
    "invalid_shortcut": "I can't press that shortcut.",
    "confirmation_invalid": "That approval is no longer valid.",
    "not_permitted": "That isn't permitted.",
    "no_browser": "No allowed web browser is available.",
    "focus_changed": "{app} lost focus before I could finish, so I stopped.",
    "capture_failed": "I couldn't see the {app} window.",
    "failed": "That didn't work in {app}.",
}
_REASONS_FA = {
    "not_installed": "{app} روی این مک نصب نیست.",
    "app_not_allowed": "{app} مجاز نیست. در دسترسی‌ها فعالش کنید.",
    "not_opened": "{app} باز نشد.",
    "result_not_found": "در اسپاتیفای جستجو کردم ولی چیزی برای پخش پیدا نکردم.",
    "password_field": "اینجا فیلد رمزه؛ توش تایپ نمی‌کنم.",
    "not_verified_type": "تایپ کردم ولی متن نشون داده نشد.",
    "not_verified_click": "کلیک کردم ولی چیزی عوض نشد.",
    "automation_required": "اول باید در تنظیمات سیستم ← حریم خصوصی ← Automation اجازه بدید سام {app} رو کنترل کنه.",
    "spotify_not_connected": "پخش یه آهنگ مشخص به اتصال اسپاتیفای نیاز داره که هنوز تنظیم نشده. می‌تونم پخش، توقف یا رد کنم.",
    "not_supported": "این کار روی این مک پشتیبانی نمی‌شه.",
    "window_phrase": "می‌تونم پنجره رو وسط بذارم، ببرم چپ یا راست، بزرگ‌تر یا کوچیک‌تر کنم.",
    "no_window": "{app} پنجره‌ای جلو نداره.",
    "window_refused": "{app} اجازه نداد پنجره‌اش رو جابه‌جا کنم.",
    "window_not_moved": "{app} پنجره‌اش رو جابه‌جا نکرد.",
    "not_verified": "اسپاتیفای جواب نداد و وضعیت پخش عوض نشد.",
    "creative_mode_off": "حالت خلاقیت محلی خاموشه. در ساختن ← تصویر روشنش کنید.",
    "model_not_installed": "مدل تصویر محلی هنوز نصب نشده. از ساختن ← تصویر نصبش کنید.",
    "prohibited_content": "این تصویر رو نمی‌سازم.",
    "invalid_prompt": "تصویر رو در یک پاراگراف کوتاه (تا ۶۰۰ نویسه) توصیف کنید.",
    "busy": "هنوز دارم تصویر قبلی رو تموم می‌کنم.",
    "image_unavailable": "ساخت تصویر روی دستگاه در این نسخه در دسترس نیست.",
    "not_verified_open": "از {app} خواستم بازش کنه، ولی پنجره‌ای باز نشد.",
    "image_in_progress": "تصویر هنوز در حال ساخته. چند لحظه دیگه دوباره بگید.",
    "no_image": "هنوز تصویری ساخته نشده.",
    "control_off": "کنترل داخل برنامه‌ها خاموشه. در تنظیمات ← دسترسی‌ها ← برنامه‌ها روشنش کنید.",
    "accessibility_required": "برای کلیک و تایپ، سام به مجوز Accessibility در تنظیمات سیستم نیاز داره.",
    "screen_recording_required": "برای پیدا کردن چیزها روی صفحه، سام به مجوز Screen Recording نیاز داره.",
    "no_target_app": "متوجه نشدم کدوم برنامه منظورتونه. بیاریدش جلو و دوباره بگید.",
    "target_not_found": "اون رو روی صفحه‌ی {app} پیدا نکردم.",
    "vision_unavailable": "پیدا کردن چیزها روی صفحه به مدل بینایی محلی نیاز داره که فعال نیست.",
    "invalid_text": "فقط یک خط متن ساده (تا ۵۰۰ نویسه) رو می‌تونم تایپ کنم.",
    "invalid_shortcut": "این میان‌بر رو نمی‌تونم بزنم.",
    "confirmation_invalid": "اون تأیید دیگه معتبر نیست.",
    "not_permitted": "این کار مجاز نیست.",
    "no_browser": "هیچ مرورگر مجازی در دسترس نیست.",
    "focus_changed": "{app} قبل از تموم شدن کار از جلو رفت، پس متوقف شدم.",
    "capture_failed": "پنجره‌ی {app} رو نتونستم ببینم.",
    "failed": "این کار در {app} انجام نشد.",
}


def _remember(store: OrderedDict[str, Any], key: str, value: Any) -> None:
    store[key] = value
    while len(store) > 16:
        store.popitem(last=False)


__all__ = [
    "ActionStatus",
    "CdiResult",
    "CdiRouter",
    "Intent",
    "parse_intent",
    "parse_shortcut",
    "reply",
]
