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


def status() -> dict[str, str]:
    def state(value: bool | None) -> str:
        return "unknown" if value is None else "granted" if value else "required"

    return {
        "accessibility": state(accessibility_granted()),
        "screen_recording": state(screen_recording_granted()),
        # macOS asks per target app on first use; there is no preflight API.
        "automation": "asked_on_first_use",
        "full_disk_access": "not_requested",
    }


def open_settings(name: str) -> bool:
    url = SETTINGS_URLS.get(name)
    if url is None:
        return False
    try:
        return (
            subprocess.run(
                ["/usr/bin/open", url], capture_output=True, timeout=10, check=False
            ).returncode
            == 0
        )
    except Exception:
        return False


__all__ = ["SETTINGS_URLS", "open_settings", "status"]
