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


def open_settings(name: str) -> bool:
    url = SETTINGS_URLS.get(name)
    if url is None:
        return False
    if name in ("accessibility", "screen_recording"):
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
    "automation_state",
    "open_settings",
    "request_registration",
    "status",
]
