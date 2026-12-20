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
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any
from urllib.parse import quote_plus

from sam.apps.commands import AppCommandOutcome, AppCommandRouter
from sam.apps.service import AppActionResult
from sam.cdi import registry as caps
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
_MEDIA_NOUN = r"(?:the\s+|some\s+|my\s+)?(?:music|song|track|playback|spotify)"

_EN: list[tuple[re.Pattern[str], str, str]] = [
    (re.compile(rf"^(?:play|resume|start|unpause)(?:\s+{_MEDIA_NOUN})?(?:\s+(?:on|in)\s+spotify)?$", re.I), caps.MEDIA_PLAYBACK, "play"),
    (re.compile(rf"^(?:pause|stop)(?:\s+{_MEDIA_NOUN})(?:\s+(?:on|in)\s+spotify)?$|^pause$", re.I), caps.MEDIA_PLAYBACK, "pause"),
    (re.compile(r"^(?:(?:play\s+)?(?:the\s+)?next(?:\s+(?:song|track))?|skip(?:\s+(?:this\s+)?(?:song|track))?)$", re.I), caps.MEDIA_PLAYBACK, "next"),
    (re.compile(r"^(?:(?:play\s+)?(?:the\s+)?(?:previous|last)\s+(?:song|track)|previous|go back a (?:song|track))$", re.I), caps.MEDIA_PLAYBACK, "previous"),
    (re.compile(r"^(?:what(?:'s| is)\s+(?:playing|this song)(?:\s+(?:now|on spotify))?|what song is (?:this|playing))$", re.I), caps.MEDIA_PLAYBACK, "now_playing"),
    (re.compile(r"^scroll\s+(?P<arg>down|up)(?:\s+(?:a\s+bit|a\s+little|more|some))?$", re.I), caps.SCROLL, "scroll"),
    (re.compile(r"^type(?:\s+in|\s+out)?[\s:]+(?P<arg>.+)$", re.I | re.S), caps.KEYBOARD_TYPE, "type"),
    (re.compile(r"^(?:click|tap)(?:\s+on)?\s+(?P<arg>.+)$", re.I), caps.MOUSE_CLICK, "click"),
    (re.compile(r"^double[\s-]?click(?:\s+on)?\s+(?P<arg>.+)$", re.I), caps.MOUSE_CLICK, "double_click"),
    (re.compile(r"^right[\s-]?click(?:\s+on)?\s+(?P<arg>.+)$", re.I), caps.MOUSE_CLICK, "right_click"),
    (re.compile(r"^press\s+(?P<arg>(?:(?:cmd|command|shift|ctrl|control|option|alt)\s*\+\s*)*(?:[a-z0-9]|return|enter|escape|tab|space|up|down|left|right))$", re.I), caps.KEYBOARD_SHORTCUT, "shortcut"),
    (re.compile(r"^(?:move|resize)\s+(?:this|the)\s+window\b.*$", re.I), caps.WINDOW_MOVE, "move_window"),
]  # fmt: skip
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
    r"^play\s+(?P<q>.+?)\s+(?:on|in|from)\s+spotify$|^play\s+(?:the\s+)?(?:song|artist|album|playlist)\s+(?P<q2>.+)$",
    re.I,
)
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
    text = _PLEASE.sub("", text)
    return _TAIL.sub("", text).strip()


def parse_intent(text: str) -> Intent | None:
    said = clean(text)
    if not said:
        return None
    for pattern, capability, verb in (*_EN, *_FA):
        match = pattern.match(said)
        if match is None:
            continue
        groups = match.groupdict()
        argument = groups.get("arg") or groups.get("arg2")
        return Intent(capability, verb, argument.strip() if argument else None)
    specific = _SPECIFIC.match(said)
    if specific:
        query = specific.group("q") or specific.group("q2")
        return Intent(caps.MEDIA_SPECIFIC, "play_specific", query)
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
    ) -> None:
        self.apps = apps
        self.control = apps.control
        self.spotify = spotify
        self.input = input_backend
        self.locator = locator
        self.settings = settings
        self.registry = registry or CapabilityRegistry()
        self.clock = clock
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
        in-app control on. Mouse/screen steps are confirmed each time unless
        Power User mode is on (or the app itself is confirm-each-time);
        keyboard is HIGH and always confirmed by policy."""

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
        reg.register(
            caps.MEDIA_SPECIFIC,
            lambda: CapabilityStatus(caps.MEDIA_SPECIFIC, False, "not_configured"),
        )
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
        reg.register(
            caps.WINDOW_MOVE,
            lambda: CapabilityStatus(caps.WINDOW_MOVE, False, "not_supported"),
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
        intent = parse_intent(text)
        if intent is None:
            routed = self._route_open(text, language, execution_id)
            if routed is not None:
                return routed
            return self.apps.handle(text, language, execution_id)
        result = self._execute(intent, None)
        if (
            result.status is ActionStatus.CONFIRM_REQUIRED
            and execution_id
            and result.confirmation_id
        ):
            _remember(self._by_execution, execution_id, result.confirmation_id)
        return AppCommandOutcome(self._app_result(result), reply(result, fa))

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
        launched = self.control.launch(browser, url, target_label=label)
        if launched.status == "confirmation_required" and launched.confirmation_id:
            self.apps._pending[launched.confirmation_id] = (browser, url, label)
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
            return CdiResult(
                caps.MEDIA_SPECIFIC,
                ActionStatus.NOT_AVAILABLE,
                "Spotify",
                SPOTIFY,
                "spotify_not_connected",
            )
        if intent.capability == caps.WINDOW_MOVE:
            return CdiResult(
                caps.WINDOW_MOVE, ActionStatus.NOT_AVAILABLE, reason="not_supported"
            )
        return self._computer(intent, confirmation_id)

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
        outcome = self.spotify.run(verb)  # type: ignore[arg-type]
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
        self, intent: Intent, confirmation_id: str | None, point: Any = None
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
        if verb in ("click", "double_click", "right_click") and point is None:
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
        try:
            self.input.activate(target.bundle_id)
            if verb == "scroll":
                self.input.scroll(-5 if argument in ("down", "پایین") else 5)
            elif verb == "type":
                self.input.type_text(argument)
            elif verb == "shortcut":
                modifiers, key = parse_shortcut(argument) or ((), "")
                self.input.shortcut(modifiers, key)
            else:
                count = 2 if verb == "double_click" else 1
                button = "right" if verb == "right_click" else "left"
                self.input.click(point.x, point.y, button=button, count=count)
        except Exception:
            return CdiResult(
                action, ActionStatus.FAILED, name, target.bundle_id, "execution_failed"
            )
        # Verify: the action landed in the app the owner allowed.
        after = self.input.target_app(frozenset({SAM_BUNDLE}))
        if after is None or after.bundle_id != target.bundle_id:
            return CdiResult(
                action, ActionStatus.FAILED, name, target.bundle_id, "focus_changed"
            )
        return CdiResult(
            action,
            ActionStatus.SUCCESS,
            name,
            target.bundle_id,
            detail={"verb": verb, "what": argument[:80] if verb != "type" else ""},
        )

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
}
_VERB_LABEL = {
    "scroll": "Scrolled",
    "click": "Clicked",
    "double_click": "Double-clicked",
    "right_click": "Right-clicked",
    "type": "Typed text",
    "shortcut": "Pressed a shortcut",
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
    caps.WINDOW_MOVE: "Move window",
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
    caps.MOUSE_CLICK: "Clicked it.",
    caps.KEYBOARD_TYPE: "Typed it.",
    caps.KEYBOARD_SHORTCUT: "Done.",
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
}
_REASONS_EN = {
    "not_installed": "{app} isn't installed on this Mac.",
    "app_not_allowed": "I don't have permission to control {app} yet. You can allow it in Settings → Access & Permissions → Applications.",
    "automation_required": "macOS needs your OK first: allow Sam to control {app} in System Settings → Privacy & Security → Automation, then ask again.",
    "spotify_not_connected": "Playing a specific song needs the Spotify connection, which isn't set up yet. I can play, pause, skip or go back.",
    "not_supported": "Moving windows isn't supported yet.",
    "control_off": "In-app control is off. Turn on “Let Sam control allowed apps” in Settings → Access & Permissions → Applications.",
    "accessibility_required": "Sam needs Accessibility permission to click and type. Open System Settings → Privacy & Security → Accessibility and turn on Sam.",
    "screen_recording_required": "To find things on screen, Sam needs Screen Recording permission in System Settings → Privacy & Security.",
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
    "app_not_allowed": "هنوز اجازه‌ی کنترل {app} رو ندارم. می‌تونید در تنظیمات ← دسترسی‌ها ← برنامه‌ها اجازه بدید.",
    "automation_required": "اول باید در تنظیمات سیستم ← حریم خصوصی ← Automation اجازه بدید سام {app} رو کنترل کنه.",
    "spotify_not_connected": "پخش یه آهنگ مشخص به اتصال اسپاتیفای نیاز داره که هنوز تنظیم نشده. می‌تونم پخش، توقف یا رد کنم.",
    "not_supported": "جابه‌جا کردن پنجره هنوز پشتیبانی نمی‌شه.",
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
