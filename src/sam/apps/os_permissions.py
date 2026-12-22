"""macOS privacy permissions Sam's app control may need, read-only.

Sam asks for the minimum: Accessibility (only to click and type for you),
Screen Recording (only for a bounded screenshot you request) and Automation
(per app, asked by macOS on first use). Launching or opening apps needs none
of these. Full Disk Access is never requested.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import subprocess
import threading
from typing import Literal

PermissionName = Literal[
    "accessibility", "screen_recording", "automation", "microphone"
]
_PRIVACY = "x-apple.systempreferences:com.apple.preference.security?Privacy_"
SETTINGS_URLS: dict[str, str] = {
    "accessibility": _PRIVACY + "Accessibility",
    "screen_recording": _PRIVACY + "ScreenCapture",
    "automation": _PRIVACY + "Automation",
    "microphone": _PRIVACY + "Microphone",
}


def _framework(name: str) -> ctypes.CDLL | None:
    path = ctypes.util.find_library(name)
    try:
        return ctypes.CDLL(path) if path else None
    except OSError:
        return None


def accessibility_granted() -> bool | None:
    lib = _framework("ApplicationServices")
    if lib is None:
        return None
    try:
        lib.AXIsProcessTrusted.restype = ctypes.c_bool
        return bool(lib.AXIsProcessTrusted())
    except AttributeError:
        return None


def screen_recording_granted() -> bool | None:
    lib = _framework("CoreGraphics")
    if lib is None:
        return None
    try:
        lib.CGPreflightScreenCaptureAccess.restype = ctypes.c_bool
        return bool(lib.CGPreflightScreenCaptureAccess())
    except AttributeError:
        return None


class _AEDesc(ctypes.Structure):
    _fields_ = [("descriptorType", ctypes.c_uint32), ("dataHandle", ctypes.c_void_p)]


def _fourcc(code: bytes) -> int:
    return int.from_bytes(code, "big")


# AEDeterminePermissionToAutomateTarget results.
_AUTOMATION = {
    0: "granted",
    -1743: "denied",  # errAEEventNotPermitted
    -1744: "not_determined",  # errAEEventWouldRequireUserConsent
    -600: "not_running",  # procNotFound: can only be checked while it runs
}


def automation_state(bundle_id: str) -> str:
    """Whether macOS lets Sam send Apple Events to ``bundle_id``, WITHOUT ever
    showing the consent prompt (askUserIfNeeded = false). Read-only."""

    lib = _framework("CoreServices")
    if lib is None or not bundle_id.isascii() or len(bundle_id) > 200:
        return "unknown"
    try:
        create = lib.AECreateDesc
        create.restype = ctypes.c_int16
        create.argtypes = [
            ctypes.c_uint32,
            ctypes.c_void_p,
            ctypes.c_long,
            ctypes.POINTER(_AEDesc),
        ]
        determine = lib.AEDeterminePermissionToAutomateTarget
        determine.restype = ctypes.c_int32
        determine.argtypes = [
            ctypes.POINTER(_AEDesc),
            ctypes.c_uint32,
            ctypes.c_uint32,
            ctypes.c_bool,
        ]
        lib.AEDisposeDesc.argtypes = [ctypes.POINTER(_AEDesc)]
    except AttributeError:
        return "unknown"
    raw = bundle_id.encode()
    desc = _AEDesc()
    if create(_fourcc(b"bund"), raw, len(raw), ctypes.byref(desc)) != 0:
        return "unknown"
    try:
        wildcard = _fourcc(b"****")
        code = determine(ctypes.byref(desc), wildcard, wildcard, False)
    finally:
        lib.AEDisposeDesc(ctypes.byref(desc))
    return _AUTOMATION.get(code, "unknown")


_automation_cache: dict[str, str] = {}
_automation_checks: dict[str, threading.Thread] = {}
_automation_lock = threading.Lock()


def automation_state_bounded(bundle_id: str, timeout: float = 1.0) -> str:
    """``automation_state`` without ever blocking a caller for long.

    macOS can hold ``AEDeterminePermissionToAutomateTarget`` for minutes (seen
    live while the target app was busy) even with the prompt disabled. The
    check runs on one daemon thread per target; a caller waits at most
    ``timeout`` and otherwise gets the last known answer (or
    ``not_determined``). At most one check per target is ever in flight."""

    with _automation_lock:
        check = _automation_checks.get(bundle_id)
        if check is None or not check.is_alive():

            def work() -> None:
                _automation_cache[bundle_id] = automation_state(bundle_id)

            check = threading.Thread(
                target=work, name=f"automation-check-{bundle_id}", daemon=True
            )
            _automation_checks[bundle_id] = check
            check.start()
    check.join(timeout)
    return _automation_cache.get(bundle_id, "not_determined")


def status(automation_targets: tuple[str, ...] = ()) -> dict[str, str]:
    def state(value: bool | None) -> str:
        return "unknown" if value is None else "granted" if value else "required"

    return {
        "accessibility": state(accessibility_granted()),
        "screen_recording": state(screen_recording_granted()),
        # macOS asks per target app on first use; read without prompting.
        "automation": "asked_on_first_use",
        **{f"automation:{b}": automation_state_bounded(b) for b in automation_targets},
        "full_disk_access": "not_requested",
    }


def request_registration(name: str) -> bool:
    """Owner-pressed only: ask macOS to list THIS build of Sam in the pane
    (and show the system's own prompt). It never grants anything: the owner
    still decides in System Settings. Each ad-hoc build is a new identity to
    macOS, so without this the owner may be toggling an older build's row."""

    if name == "accessibility":
        ax = _framework("ApplicationServices")
        cf = _framework("CoreFoundation")
        if ax is None or cf is None:
            return False
        try:
            key = ctypes.c_void_p.in_dll(ax, "kAXTrustedCheckOptionPrompt")
            true = ctypes.c_void_p.in_dll(cf, "kCFBooleanTrue")
            cf.CFDictionaryCreate.restype = ctypes.c_void_p
            cf.CFDictionaryCreate.argtypes = [
                ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p),
                ctypes.POINTER(ctypes.c_void_p), ctypes.c_long,
                ctypes.c_void_p, ctypes.c_void_p,
            ]  # fmt: skip
            cf.CFRelease.argtypes = [ctypes.c_void_p]
            keys = (ctypes.c_void_p * 1)(key.value)
            values = (ctypes.c_void_p * 1)(true.value)
            options = cf.CFDictionaryCreate(None, keys, values, 1, None, None)
            ax.AXIsProcessTrustedWithOptions.restype = ctypes.c_bool
            ax.AXIsProcessTrustedWithOptions.argtypes = [ctypes.c_void_p]
            ax.AXIsProcessTrustedWithOptions(options)
            if options:
                cf.CFRelease(options)
            return True
        except (AttributeError, ValueError):
            return False
    if name == "screen_recording":
        cg = _framework("CoreGraphics")
        if cg is None:
            return False
        try:
            cg.CGRequestScreenCaptureAccess.restype = ctypes.c_bool
            cg.CGRequestScreenCaptureAccess()
            return True
        except AttributeError:
            return False
    return False


# ---------------------------------------------------------------- macOS 27.3
# Computer control on macOS 27.3+: "Privacy & Security → System & App
# Protection Override" (TCCServiceAccessibility, renamed) lists apps that have
# REQUESTED to control specific apps; the owner then chooses, per target app,
# "Ask First" or "Always" (or, separately, "Control Your Entire Mac and All
# Apps"). The documented request is AXIsProcessTrustedWithOptions with
# kAXTrustedCheckOptionTargetBundleIdentifier (+ kAXTrustedCheckOptionPrompt).
# The pane now called "Accessibility" (TCCServiceAccessibilityApps) is only for
# apps with an Accessibility designation, which Sam is not. No entitlement is
# involved. Nothing here ever grants access: macOS asks, the owner decides.

ALL_APPLICATIONS = "*all*"
# The apps Sam's workflows control; requests name only these.
WORKFLOW_APPS: tuple[str, ...] = (
    "com.apple.TextEdit", "com.apple.finder", "com.apple.Safari",
    "com.spotify.client", "com.microsoft.VSCode", "com.apple.Preview",
)  # fmt: skip  # Sam's marker; the API constant is looked up below


def targeted_control_supported() -> bool:
    ax = _framework("ApplicationServices")
    if ax is None:
        return False
    try:
        ctypes.c_void_p.in_dll(ax, "kAXTrustedCheckOptionTargetBundleIdentifier")
        return True
    except ValueError:
        return False


def _ax_trusted(targets: tuple[str, ...] | None, prompt: bool) -> bool | None:
    """AXIsProcessTrustedWithOptions with an optional target list. ``None``:
    the API (or the 27.3 target option) isn't available."""

    ax = _framework("ApplicationServices")
    cf = _framework("CoreFoundation")
    if ax is None or cf is None:
        return None
    created: list[int] = []
    try:
        cf.CFStringCreateWithCString.restype = ctypes.c_void_p
        cf.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
        cf.CFArrayCreate.restype = ctypes.c_void_p
        cf.CFArrayCreate.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p), ctypes.c_long, ctypes.c_void_p]
        cf.CFDictionaryCreate.restype = ctypes.c_void_p
        cf.CFDictionaryCreate.argtypes = [
            ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(ctypes.c_void_p), ctypes.c_long,
            ctypes.c_void_p, ctypes.c_void_p,
        ]  # fmt: skip
        cf.CFRelease.argtypes = [ctypes.c_void_p]
        array_callbacks = ctypes.c_void_p.in_dll(cf, "kCFTypeArrayCallBacks")
        key_callbacks = ctypes.c_void_p.in_dll(cf, "kCFTypeDictionaryKeyCallBacks")
        value_callbacks = ctypes.c_void_p.in_dll(cf, "kCFTypeDictionaryValueCallBacks")
        keys: list[int] = []
        values: list[int] = []
        if prompt:
            keys.append(ctypes.c_void_p.in_dll(ax, "kAXTrustedCheckOptionPrompt").value or 0)
            values.append(ctypes.c_void_p.in_dll(cf, "kCFBooleanTrue").value or 0)
        if targets is not None:
            target_key = ctypes.c_void_p.in_dll(ax, "kAXTrustedCheckOptionTargetBundleIdentifier")
            items: list[int] = []
            for target in targets:
                if target == ALL_APPLICATIONS:
                    items.append(ctypes.c_void_p.in_dll(ax, "kAXTrustedCheckTargetAllApplications").value or 0)
                else:
                    ref = cf.CFStringCreateWithCString(None, target.encode(), 0x08000100)
                    created.append(ref)
                    items.append(ref)
            raw = (ctypes.c_void_p * len(items))(*items)
            array = cf.CFArrayCreate(None, raw, len(items), ctypes.addressof(array_callbacks))
            created.append(array)
            keys.append(target_key.value or 0)
            values.append(array)
        k = (ctypes.c_void_p * len(keys))(*keys)
        v = (ctypes.c_void_p * len(values))(*values)
        options = cf.CFDictionaryCreate(
            None, k, v, len(keys), ctypes.addressof(key_callbacks), ctypes.addressof(value_callbacks)
        )
        created.append(options)
        ax.AXIsProcessTrustedWithOptions.restype = ctypes.c_bool
        ax.AXIsProcessTrustedWithOptions.argtypes = [ctypes.c_void_p]
        return bool(ax.AXIsProcessTrustedWithOptions(options))
    except (AttributeError, ValueError):
        return None
    finally:
        for ref in created:
            if ref:
                cf.CFRelease(ref)


# macOS answers trust checks from a per-process cache: a grant the owner makes
# while Sam runs isn't seen until restart (observed live on 27.3). When the
# in-process answer is "no", re-ask from a short-lived child process (still
# attributed to Sam.app), at most every few seconds. A stale "yes" is safe:
# macOS refuses the actual request (kAXErrorAPIDisabled).
_FRESH_CODE = (
    "import json,sys;sys.path[:0]=json.loads(sys.argv[1]);"
    "from sam.apps import os_permissions as o;"
    "t=sys.argv[2:];print(json.dumps({"
    "'any':o.accessibility_granted(),'all':o._ax_trusted((o.ALL_APPLICATIONS,),False)"
    " if o.targeted_control_supported() else o.accessibility_granted(),"
    "'targets':{b:o._ax_trusted((b,),False) for b in t}"
    " if o.targeted_control_supported() else {}}))"
)
_fresh_cache: dict[str, object] = {}
_FRESH_TTL = 3.0


def fresh_trust(targets: tuple[str, ...] = ()) -> dict[str, object] | None:
    import json
    import sys
    import time

    key = ",".join(targets)
    cached = _fresh_cache.get(key)
    now = time.monotonic()
    if isinstance(cached, tuple) and now - cached[0] < _FRESH_TTL:
        return cached[1]  # type: ignore[no-any-return]
    try:
        done = subprocess.run(
            [sys.executable, "-I", "-B", "-c", _FRESH_CODE,
             json.dumps([p for p in sys.path if p]), *targets],
            capture_output=True, text=True, timeout=10, check=False,
        )  # fmt: skip
        value = json.loads(done.stdout) if done.returncode == 0 else None
    except Exception:
        value = None
    if isinstance(value, dict):
        _fresh_cache[key] = (now, value)
        return value
    return None


def accessibility_granted_fresh() -> bool:
    """In-process check first; on "no", one fresh re-check (see above)."""

    if accessibility_granted():
        return True
    fresh = fresh_trust()
    return bool(fresh and fresh.get("any"))


def control_allowed(bundle_id: str) -> bool | None:
    """May Sam control this app (macOS 27.3 per-app grant, or full override)?
    Read-only: never prompts."""

    if not targeted_control_supported():
        return accessibility_granted()
    return _ax_trusted((bundle_id,), prompt=False)


def full_override_allowed() -> bool | None:
    if not targeted_control_supported():
        return accessibility_granted()
    return _ax_trusted((ALL_APPLICATIONS,), prompt=False)


def request_control(targets: tuple[str, ...], *, everything: bool = False) -> bool:
    """Owner-pressed only. Asks macOS for control of exactly ``targets`` (or,
    when the owner explicitly chooses the advanced option, all apps). macOS
    shows its own prompt and lists Sam under "Recently Requested". Grants
    nothing by itself."""

    if not targeted_control_supported():
        return request_registration("accessibility")
    wanted = (ALL_APPLICATIONS,) if everything else targets
    if not wanted:
        return False
    return _ax_trusted(wanted, prompt=True) is not None


def probe_app(bundle_id: str) -> str:
    """One harmless, read-only accessibility request to a RUNNING app (its
    role attribute): "ok", "not_allowed" (kAXErrorAPIDisabled),
    "not_running" or "error". A real request is what registers Sam as a
    requester for that app."""

    ax = _framework("ApplicationServices")
    cf = _framework("CoreFoundation")
    if ax is None or cf is None:
        return "error"
    pid = _pid_of(bundle_id)
    if pid is None:
        return "not_running"
    try:
        ax.AXUIElementCreateApplication.restype = ctypes.c_void_p
        ax.AXUIElementCreateApplication.argtypes = [ctypes.c_int32]
        ax.AXUIElementCopyAttributeValue.restype = ctypes.c_int32
        ax.AXUIElementCopyAttributeValue.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        ax.AXUIElementSetMessagingTimeout.argtypes = [ctypes.c_void_p, ctypes.c_float]
        cf.CFStringCreateWithCString.restype = ctypes.c_void_p
        cf.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
        cf.CFRelease.argtypes = [ctypes.c_void_p]
        app = ax.AXUIElementCreateApplication(pid)
        ax.AXUIElementSetMessagingTimeout(app, ctypes.c_float(1.0))
        attr = cf.CFStringCreateWithCString(None, b"AXRole", 0x08000100)
        out = ctypes.c_void_p()
        code = ax.AXUIElementCopyAttributeValue(app, attr, ctypes.byref(out))
        for ref in (out.value, attr, app):
            if ref:
                cf.CFRelease(ref)
    except (AttributeError, ValueError):
        return "error"
    return "ok" if code == 0 else "not_allowed" if code == -25211 else "error"


def _pid_of(bundle_id: str) -> int | None:
    try:
        out = subprocess.run(
            ["/usr/bin/lsappinfo", "info", "-only", "pid", bundle_id],
            capture_output=True, text=True, timeout=3, check=False,
        ).stdout  # fmt: skip
    except Exception:
        return None
    import re

    match = re.search(r"\bpid\s*=\s*(\d+)", out)
    return int(match.group(1)) if match else None


def open_settings(name: str) -> bool:
    url = SETTINGS_URLS.get(name)
    if url is None:
        return False
    if name == "accessibility" and targeted_control_supported():
        # macOS 27.3: a targeted request is what lists Sam in System & App
        # Protection Override ("Recently Requested").
        request_control(WORKFLOW_APPS)
    elif name in ("accessibility", "screen_recording"):
        request_registration(name)
    try:
        return (
            subprocess.run(
                ["/usr/bin/open", url], capture_output=True, timeout=10, check=False
            ).returncode
            == 0
        )
    except Exception:
        return False


__all__ = [
    "SETTINGS_URLS",
    "control_allowed",
    "full_override_allowed",
    "probe_app",
    "request_control",
    "targeted_control_supported",
    "automation_state",
    "open_settings",
    "request_registration",
    "status",
]
