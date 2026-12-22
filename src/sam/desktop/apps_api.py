"""Settings → Access & Permissions → Applications (owner-bound routes only).

The owner allows, requires confirmation for, or denies each discovered app;
the PermissionEngine grants are rebuilt from those decisions. "Test access"
and "Open app" go through the same PermissionEngine path as a voice command.
The LLM can never call these routes.
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from sam.apps import computer_control, os_permissions
from sam.apps.access import valid_place
from sam.apps.agent import activity_entry
from sam.apps.catalog import BUNDLE_ID
from sam.cdi.spotify import SPOTIFY
from sam.desktop.api import _challenge
from sam.desktop.models import Challenge
from sam.desktop.runtime import DesktopRuntime
from sam.desktop.security import owner_bridge_runtime

router = APIRouter(prefix="/desktop/v1", tags=["desktop-apps"])
_owner_runtime = Depends(owner_bridge_runtime)

AppState = Literal["not_allowed", "allowed", "confirm_required", "unavailable"]


class _Request(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class AppAccessRequest(_Request):
    bundle_id: str = Field(pattern=BUNDLE_ID.pattern)
    state: Literal["allowed", "confirm_required", "not_allowed"]


class AppOpenRequest(_Request):
    """Open one app (Settings "Test access"), or retry ONE pending voice/chat
    action by its confirmation id (the id alone names the app and target)."""

    bundle_id: str | None = Field(default=None, pattern=BUNDLE_ID.pattern)
    confirmation_id: str | None = Field(default=None, max_length=128)


class PlaceRequest(_Request):
    name: str = Field(min_length=1, max_length=60, pattern=r"^[^/\\\r\n\t]+$")
    path: str | None = Field(default=None, max_length=1024)


class OSSettingsRequest(_Request):
    permission: Literal["accessibility", "screen_recording", "automation", "microphone"]


class AppTestRequest(_Request):
    """Owner's "Test" button: an app (by bundle id) or a macOS permission.
    Read-only checks; nothing is clicked, typed or sent."""

    target: str = Field(
        pattern=r"^(?:accessibility|screen_recording|automation|web|"
        + BUNDLE_ID.pattern.strip("^$")
        + r")$"
    )


class AppTestResponse(BaseModel):
    status: Literal["working", "needs", "blocked", "not_installed"]
    message: str


class ControlRequest(_Request):
    """Owner-only: in-app control (mouse, keyboard, playback) and Power User
    mode. Trusted configuration; no model or tool can reach this route."""

    control: bool | None = None
    power_user: bool | None = None
    web_research: bool | None = None


class CapabilityEntry(BaseModel):
    name: str
    available: bool
    reason: str | None = None


class AppEntry(BaseModel):
    bundle_id: str
    name: str
    state: AppState


class AppsStatus(BaseModel):
    available: bool
    # PRIVATE (open allowed apps only), BALANCED (in-app control, each click
    # asks), POWER USER (routine clicks/scrolls in allowed apps don't ask).
    preset: Literal["private", "balanced", "power_user"] = "private"
    apps: list[AppEntry] = []
    places: dict[str, str] = {}
    os_permissions: dict[str, str] = {}
    control: bool = False
    power_user: bool = False
    capabilities: list[CapabilityEntry] = []
    # Live web research: allowed / blocked (owner switch) / offline (Offline
    # Only mode) / unavailable (not part of this build).
    web_research: Literal["allowed", "blocked", "offline", "unavailable"] = (
        "unavailable"
    )


def _web_state(
    runtime: DesktopRuntime,
) -> Literal["allowed", "blocked", "offline", "unavailable"]:
    if getattr(runtime, "research", None) is None:
        return "unavailable"
    from sam.desktop.runtime import research_unavailable

    reason = research_unavailable(runtime)
    return (
        "offline"
        if reason == "offline_only"
        else "blocked"
        if reason == "owner_disabled"
        else "allowed"
    )


class AppActionResponse(BaseModel):
    status: Literal["ok", "confirmation_required", "denied", "not_found", "failed"]
    app_name: str | None = None
    confirmation_id: str | None = None
    reason_code: str | None = None
    message: str | None = None
    reference_id: str | None = None
    challenge: Challenge | None = None


def _status(runtime: DesktopRuntime, *, refresh: bool = False) -> AppsStatus:
    control = runtime.app_control
    if control is None:
        return AppsStatus(available=False, web_research=_web_state(runtime))
    states = control.store.states()
    apps = control.catalog.apps(refresh=refresh)
    entries = [
        AppEntry(
            bundle_id=bundle,
            name=app.name,
            state=(
                "allowed"
                if states.get(bundle) == "allowed"
                else "confirm_required"
                if states.get(bundle) == "confirm"
                else "not_allowed"
            ),
        )
        for bundle, app in apps.items()
    ]
    # Decisions for apps no longer installed stay visible as UNAVAILABLE.
    entries += [
        AppEntry(bundle_id=b, name=b, state="unavailable")
        for b in states
        if b not in apps
    ]
    entries.sort(key=lambda e: (e.state == "not_allowed", e.name.lower()))
    cdi = getattr(runtime, "app_commands", None)
    registry = getattr(cdi, "registry", None)
    return AppsStatus(
        available=True,
        apps=entries,
        places=control.store.places(),
        os_permissions=os_permissions.status(
            # Automation is per target app; CDI sends Apple Events only to
            # Spotify (fixed scripts). Read without ever prompting.
            (SPOTIFY,) if control.catalog.get(SPOTIFY) is not None else ()
        ),
        control=runtime.owner_settings.choice("apps.control") == "on",
        power_user=runtime.owner_settings.choice("apps.power_user") == "on",
        preset=(
            "private"
            if runtime.owner_settings.choice("apps.control") != "on"
            else "power_user"
            if runtime.owner_settings.choice("apps.power_user") == "on"
            else "balanced"
        ),
        capabilities=[
            CapabilityEntry(name=c.name, available=c.available, reason=c.reason)
            for c in (registry.all() if registry is not None else [])
        ],
        web_research=_web_state(runtime),
    )


def _web_test(runtime: DesktopRuntime) -> AppTestResponse:
    """One real, harmless search (no page opened) through the same bounded
    fetcher and PermissionEngine check that chat research uses."""

    state = _web_state(runtime)
    if state == "unavailable":
        return AppTestResponse(
            status="not_installed", message="Not part of this build."
        )
    if state == "offline":
        return AppTestResponse(status="blocked", message="Off in Offline Only mode.")
    if state == "blocked":
        return AppTestResponse(status="blocked", message="Web research is blocked.")
    from sam.research.engine import SEARCH_URL
    from sam.research.extract import duckduckgo_results
    from sam.research.web import WebError

    engine = runtime.research
    if not engine.authorize("html.duckduckgo.com"):
        return AppTestResponse(status="blocked", message="Blocked in Permissions.")
    try:
        page = engine.web.post_form(SEARCH_URL, {"q": "weather", "kl": "wt-wt"})
    except WebError:
        return AppTestResponse(status="needs", message="Couldn't reach the web.")
    found = len(duckduckgo_results(page.text))
    return (
        AppTestResponse(status="working", message=f"Working. {found} results.")
        if found
        else AppTestResponse(status="needs", message="Search returned no results.")
    )


@router.post("/apps/control", response_model=AppsStatus)
def apps_control(
    payload: ControlRequest, runtime: DesktopRuntime = _owner_runtime
) -> AppsStatus:
    settings = runtime.owner_settings
    names = {
        "apps.control": "In-app control",
        "apps.power_user": "Power User mode",
        "web.research": "Web research",
    }
    for key, value in (
        ("apps.control", payload.control),
        ("apps.power_user", payload.power_user),
        ("web.research", payload.web_research),
    ):
        if value is not None:
            settings.set_choice(key, "on" if value else "off")
            runtime.activity.add(
                "permission",
                names[key] + (" turned on" if value else " turned off"),
                "changed",
            )
    cdi = getattr(runtime, "app_commands", None)
    if cdi is not None and hasattr(cdi, "sync_grants"):
        cdi.sync_grants()
    return _status(runtime)


@router.post("/apps", response_model=AppsStatus)
def apps_status(runtime: DesktopRuntime = _owner_runtime) -> AppsStatus:
    return _status(runtime, refresh=True)


@router.post("/apps/access", response_model=AppsStatus)
def apps_access(
    payload: AppAccessRequest, runtime: DesktopRuntime = _owner_runtime
) -> AppsStatus:
    control = runtime.app_control
    if control is not None:
        state = {"allowed": "allowed", "confirm_required": "confirm"}.get(payload.state)
        control.set_access(payload.bundle_id, state)  # type: ignore[arg-type]
        app = control.catalog.get(payload.bundle_id)
        runtime.activity.add(
            "permission",
            f"App access: {app.name if app else payload.bundle_id} → "
            + payload.state.replace("_", " "),
            "changed",
        )
    return _status(runtime)


@router.post("/apps/open", response_model=AppActionResponse)
def apps_launch(
    payload: AppOpenRequest, runtime: DesktopRuntime = _owner_runtime
) -> AppActionResponse:
    """Owner's "Open app" / "Test access": the same PermissionEngine path."""

    worker = getattr(runtime, "improvement_worker", None)
    if (
        payload.confirmation_id
        and worker is not None
        and worker.owns(payload.confirmation_id)
    ):
        # The next approved step of Sam's own self-improvement run.
        step = worker.resume(payload.confirmation_id)
        runtime.activity.add("improvement", "Self-improvement", step.status)
        return AppActionResponse(
            status={"refused": "denied"}.get(step.status, step.status),
            app_name="Sam",
            confirmation_id=step.confirmation_id,
            message=step.message,
            challenge=(
                _challenge(runtime, step.confirmation_id)
                if step.status == "confirmation_required"
                else None
            ),
        )
    control = runtime.app_control
    if control is None:
        return AppActionResponse(status="failed")
    result = None
    commands = getattr(runtime, "app_commands", None)
    if payload.confirmation_id and commands is not None:
        # The retry of a pending voice/chat action (same app, same target).
        pending = commands.pending_bundle(payload.confirmation_id)
        if pending is not None and payload.bundle_id not in (None, pending):
            return AppActionResponse(
                status="denied", reason_code="confirmation_invalid"
            )
        result = commands.confirm(payload.confirmation_id)
    if result is None and payload.bundle_id is None:
        return AppActionResponse(
            status="denied",
            reason_code="confirmation_invalid",
            message="That confirmation is no longer valid.",
        )
    if result is None:
        assert payload.bundle_id is not None
        result = control.launch(
            payload.bundle_id, confirmation_id=payload.confirmation_id
        )
    runtime.activity.add("apps", *activity_entry(result))
    failed = result.status != "ok"
    return AppActionResponse(
        status=result.status,
        app_name=result.app_name,
        confirmation_id=result.confirmation_id,
        reason_code=result.status if failed else None,
        message=_ACTION_MESSAGES.get(result.status),
        challenge=(
            _challenge(runtime, result.confirmation_id)
            if result.status == "confirmation_required"
            else None
        ),
    )


_ACTION_MESSAGES = {
    "confirmation_required": "Opening this app needs your confirmation.",
    "denied": "Sam isn't allowed to open this app.",
    "not_found": "That app isn't installed.",
    "failed": "That app couldn't be opened.",
}


@router.post("/apps/place", response_model=AppsStatus)
def apps_place(
    payload: PlaceRequest, runtime: DesktopRuntime = _owner_runtime
) -> AppsStatus:
    control = runtime.app_control
    if control is not None:
        if payload.path is None:
            control.store.set_place(payload.name, None)
        else:
            resolved = valid_place(payload.path)
            if resolved is not None:
                control.store.set_place(payload.name, str(resolved))
    return _status(runtime)


@router.post("/apps/test", response_model=AppTestResponse)
def apps_test(
    payload: AppTestRequest, runtime: DesktopRuntime = _owner_runtime
) -> AppTestResponse:
    """A simple "Working" or the exact missing requirement. Read-only:
    permission checks, a PermissionEngine decision, and for Spotify one
    fixed read of what's playing. Nothing is opened, clicked or typed."""

    control = runtime.app_control
    target = payload.target
    if target in ("accessibility", "screen_recording"):
        granted = (
            os_permissions.accessibility_granted()
            if target == "accessibility"
            else os_permissions.screen_recording_granted()
        )
        name = "Accessibility" if target == "accessibility" else "Screen Recording"
        result = (
            AppTestResponse(status="working", message="Working.")
            if granted
            else AppTestResponse(
                status="needs",
                message=f"macOS permission needed: turn on Sam in {name}.",
            )
        )
    elif target == "automation":
        result = _spotify_test(runtime)
    elif target == "web":
        result = _web_test(runtime)
    elif control is None or control.catalog.get(target) is None:
        result = AppTestResponse(status="not_installed", message="Not installed.")
    else:
        app = control.catalog.get(target)
        assert app is not None
        state = control.store.states().get(target)
        if state is None:
            result = AppTestResponse(
                status="blocked", message=f"{app.name} is blocked. Allow it first."
            )
        else:
            # "Ask every time" is not evaluated here: that would leave a
            # pending confirmation behind for a test nobody asked to run.
            decision = (
                control.authorize(target, "Test access") if state == "allowed" else None
            )
            if decision is not None and decision.status != "ok":
                result = AppTestResponse(
                    status="blocked", message=f"{app.name} isn't allowed."
                )
            elif target == SPOTIFY:
                result = _spotify_test(runtime)
            else:
                result = AppTestResponse(
                    status="working",
                    message="Working."
                    + (" Sam asks you first each time." if state == "confirm" else ""),
                )
    runtime.activity.add("permission", "Access tested", result.status)
    return result


def _spotify_test(runtime: DesktopRuntime) -> AppTestResponse:
    cdi = getattr(runtime, "app_commands", None)
    spotify = getattr(cdi, "spotify", None)
    if spotify is None:
        return AppTestResponse(
            status="not_installed", message="Spotify isn't available."
        )
    played = spotify.run("now_playing")
    if played.ok:
        return AppTestResponse(status="working", message="Working.")
    if played.reason == "automation_required":
        return AppTestResponse(
            status="needs",
            message="macOS permission needed: let Sam control Spotify (Automation).",
        )
    return AppTestResponse(status="needs", message="Open Spotify, then test again.")


class ComputerControlRequest(_Request):
    """Settings → Access & Permissions → Computer Control. ``request`` asks
    macOS (the system shows its own prompt); nothing here grants anything.
    ``everything`` is the advanced full override, only with ``acknowledged``."""

    action: Literal["status", "request", "retry", "open_settings"]
    targets: list[str] = Field(default_factory=list, max_length=6)
    everything: bool = False
    acknowledged: bool = False


class ControlIdentity(BaseModel):
    app_path: str | None
    bundle_id: str | None
    signing: str
    stable_signing: bool
    hardened_runtime: bool | None


class ComputerControlStatus(BaseModel):
    state: Literal[
        "not_requested", "requested", "partial", "allowed", "blocked", "unavailable"
    ]
    message: str
    os_version: str
    targeted_api: bool
    full_override: bool | None
    targets: list[AppEntry]
    requested_at: str | None
    probe: str | None
    sam_control_on: bool
    identity: ControlIdentity


_CONTROL_MESSAGES = {
    "not_requested": "Sam needs to request computer-control access first.",
    "requested": (
        "Sam has asked macOS. In System & App Protection Override, add Sam "
        "from Recently Requested and choose the apps it may control."
    ),
    "partial": "macOS lets Sam control some of its apps.",
    "allowed": "macOS lets Sam control its apps.",
    "blocked": (
        "macOS allows it, but “Allow Sam to control approved applications” "
        "is off in Sam."
    ),
    "unavailable": "Computer control isn't available on this system.",
}


def _control_status(status: computer_control.ControlStatus) -> ComputerControlStatus:
    ident = status.identity or computer_control.identity()
    return ComputerControlStatus(
        state=status.state,
        message=_CONTROL_MESSAGES[status.state],
        os_version=status.os_version,
        targeted_api=status.targeted_api,
        full_override=status.full_override,
        targets=[
            AppEntry(
                bundle_id=bundle,
                name=computer_control.CONTROL_TARGETS[bundle],
                state="allowed" if value == "allowed" else "not_allowed",
            )
            for bundle, value in status.targets.items()
        ],
        requested_at=status.requested_at,
        probe=status.probe,
        sam_control_on=status.sam_control_on,
        identity=ControlIdentity(
            app_path=ident.app_path,
            bundle_id=ident.bundle_id,
            signing=ident.signing,
            stable_signing=ident.stable,
            hardened_runtime=ident.hardened_runtime,
        ),
    )


@router.post("/apps/computer-control", response_model=ComputerControlStatus)
def apps_computer_control(
    payload: ComputerControlRequest, runtime: DesktopRuntime = _owner_runtime
) -> ComputerControlStatus:
    settings = runtime.owner_settings
    if payload.action == "open_settings":
        computer_control.open_settings()
        return _control_status(computer_control.status(settings))
    if payload.action in ("request", "retry"):
        if payload.everything and not payload.acknowledged:
            return _control_status(computer_control.status(settings))
        targets = tuple(
            t for t in payload.targets if t in computer_control.CONTROL_TARGETS
        )
        result = computer_control.request(
            settings, targets, everything=payload.everything
        )
        runtime.activity.add(
            "apps",
            "Asked macOS for computer control"
            + (" of the whole Mac" if payload.everything else ""),
            result.state.replace("_", " "),
        )
        return _control_status(result)
    return _control_status(computer_control.status(settings))


@router.post("/apps/os-settings", response_model=AppsStatus)
def apps_os_settings(
    payload: OSSettingsRequest, runtime: DesktopRuntime = _owner_runtime
) -> AppsStatus:
    """Open the matching System Settings pane; Sam never changes it itself."""

    os_permissions.open_settings(payload.permission)
    return _status(runtime)


__all__ = ["router"]
