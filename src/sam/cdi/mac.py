"""Bounded macOS input, window and capture primitives for CDI.

Only the calls CDI's ActionExecutor makes after PermissionEngine allowed an
action. Standard library only (``ctypes`` into CoreGraphics/CoreFoundation
and two fixed system binaries); nothing here decides anything, nothing runs
a shell, and no argument is ever built from model text except validated
integers and the literal characters to type.

macOS attributes these calls to Sam.app (the responsible process):
mouse/keyboard events need Accessibility, window capture needs Screen
Recording. Without them the calls are silently dropped by the OS, so CDI
checks ``accessibility_granted()`` / ``screen_capture_granted()`` first and
reports NOT_AVAILABLE with guidance instead.
"""

from __future__ import annotations

import ctypes
import os
import re
import shutil
import struct
import subprocess  # nosec B404 - fixed absolute binaries, no shell
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

LSAPPINFO = "/usr/bin/lsappinfo"
SCREENCAPTURE = "/usr/sbin/screencapture"

MAX_TYPED = 500
_TYPE_DELAY = 0.008

# Virtual key codes (ANSI layout) for the keys a bounded shortcut may use.
KEYCODES: dict[str, int] = {
    **dict(zip("asdfhgzxcv", (0, 1, 2, 3, 4, 5, 6, 7, 8, 9), strict=True)),
    "b": 11, "q": 12, "w": 13, "e": 14, "r": 15, "y": 16, "t": 17,
    "1": 18, "2": 19, "3": 20, "4": 21, "6": 22, "5": 23, "=": 24, "9": 25,
    "7": 26, "-": 27, "8": 28, "0": 29, "]": 30, "o": 31, "u": 32, "[": 33,
    "i": 34, "p": 35, "l": 37, "j": 38, "'": 39, "k": 40, ";": 41, "\\": 42,
    ",": 43, "/": 44, "n": 45, "m": 46, ".": 47,
    "return": 36, "tab": 48, "space": 49, "delete": 51, "escape": 53,
    "left": 123, "right": 124, "down": 125, "up": 126,
    "pageup": 116, "pagedown": 121, "home": 115, "end": 119,
}  # fmt: skip
MODIFIER_FLAGS = {"cmd": 0x100000, "shift": 0x20000, "ctrl": 0x40000, "alt": 0x80000}


class CGPoint(ctypes.Structure):
    _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]


class CGSize(ctypes.Structure):
    _fields_ = [("width", ctypes.c_double), ("height", ctypes.c_double)]


class CGRect(ctypes.Structure):
    _fields_ = [("origin", CGPoint), ("size", CGSize)]


@dataclass(frozen=True)
class WindowInfo:
    window_id: int
    pid: int
    x: float
    y: float
    width: float
    height: float

    def contains(self, x: float, y: float) -> bool:
        return self.x <= x < self.x + self.width and self.y <= y < self.y + self.height


@dataclass(frozen=True)
class FrontApp:
    bundle_id: str
    pid: int


@dataclass(frozen=True)
class Capture:
    """A window image held only in memory for one decision."""

    png: bytes
    window: WindowInfo
    pixel_width: int
    pixel_height: int


class _Frameworks:
    def __init__(self) -> None:
        self.cg = ctypes.CDLL(
            "/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices"
        )
        self.cf = ctypes.CDLL(
            "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation"
        )
        cg, cf = self.cg, self.cf
        vp, c_bool = ctypes.c_void_p, ctypes.c_bool
        cg.AXIsProcessTrusted.restype = c_bool
        cg.CGPreflightScreenCaptureAccess.restype = c_bool
        cg.CGEventCreateMouseEvent.restype = vp
        cg.CGEventCreateMouseEvent.argtypes = [
            vp,
            ctypes.c_uint32,
            CGPoint,
            ctypes.c_uint32,
        ]
        cg.CGEventCreateKeyboardEvent.restype = vp
        cg.CGEventCreateKeyboardEvent.argtypes = [vp, ctypes.c_uint16, c_bool]
        cg.CGEventCreateScrollWheelEvent2.restype = vp
        cg.CGEventCreateScrollWheelEvent2.argtypes = [
            vp,
            ctypes.c_uint32,
            ctypes.c_uint32,
            ctypes.c_int32,
            ctypes.c_int32,
            ctypes.c_int32,
        ]
        cg.CGEventKeyboardSetUnicodeString.argtypes = [
            vp,
            ctypes.c_ulong,
            ctypes.POINTER(ctypes.c_uint16),
        ]
        cg.CGEventSetFlags.argtypes = [vp, ctypes.c_uint64]
        cg.CGEventSetIntegerValueField.argtypes = [vp, ctypes.c_uint32, ctypes.c_int64]
        cg.CGEventPost.argtypes = [ctypes.c_uint32, vp]
        cg.CGWindowListCopyWindowInfo.restype = vp
        cg.CGWindowListCopyWindowInfo.argtypes = [ctypes.c_uint32, ctypes.c_uint32]
        cg.CGRectMakeWithDictionaryRepresentation.restype = c_bool
        cg.CGRectMakeWithDictionaryRepresentation.argtypes = [
            vp,
            ctypes.POINTER(CGRect),
        ]
        cf.CFRelease.argtypes = [vp]
        cf.CFArrayGetCount.restype = ctypes.c_long
        cf.CFArrayGetCount.argtypes = [vp]
        cf.CFArrayGetValueAtIndex.restype = vp
        cf.CFArrayGetValueAtIndex.argtypes = [vp, ctypes.c_long]
        cf.CFDictionaryGetValue.restype = vp
        cf.CFDictionaryGetValue.argtypes = [vp, vp]
        cf.CFNumberGetValue.restype = c_bool
        cf.CFNumberGetValue.argtypes = [vp, ctypes.c_int, ctypes.c_void_p]
        cf.CFStringCreateWithCString.restype = vp
        cf.CFStringCreateWithCString.argtypes = [vp, ctypes.c_char_p, ctypes.c_uint32]
        self._keys: dict[str, int] = {}

    def key(self, name: str) -> int:
        if name not in self._keys:
            self._keys[name] = self.cf.CFStringCreateWithCString(
                None, name.encode(), 0x08000100
            )
        return self._keys[name]


_fw: _Frameworks | None = None


def _frameworks() -> _Frameworks:
    global _fw
    if sys.platform != "darwin":
        raise OSError("macOS only")
    if _fw is None:
        _fw = _Frameworks()
    return _fw


# ----------------------------------------------------------- OS permission


def accessibility_granted() -> bool:
    try:
        if _frameworks().cg.AXIsProcessTrusted():
            return True
    except OSError:
        return False
    # The in-process answer is cached by macOS: a grant made while Sam runs
    # only shows up in a fresh process.
    from sam.apps.os_permissions import accessibility_granted_fresh

    return accessibility_granted_fresh()


def screen_capture_granted() -> bool:
    try:
        return bool(_frameworks().cg.CGPreflightScreenCaptureAccess())
    except OSError:
        return False


# --------------------------------------------------------------- the front


_BUNDLE = re.compile(r'(?:"CFBundleIdentifier"|bundleID)="([A-Za-z0-9.\-]+)"')
_PID = re.compile(r'(?:"pid"|\bpid)\s*=\s*(\d+)')


def front_app() -> FrontApp | None:
    """The frontmost application (bundle id + pid), from LaunchServices."""

    try:
        asn = subprocess.run(  # nosec B603
            [LSAPPINFO, "front"], capture_output=True, text=True, timeout=3, check=False
        ).stdout.strip()
        if not re.fullmatch(r"ASN:0x[0-9a-fA-F]+-0x[0-9a-fA-F]+:?", asn):
            return None
        info = subprocess.run(  # nosec B603
            [LSAPPINFO, "info", "-only", "bundleid", "-only", "pid", asn],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    bundle, pid = _BUNDLE.search(info), _PID.search(info)
    if bundle is None or pid is None:
        return None
    return FrontApp(bundle.group(1), int(pid.group(1)))


_ASN = re.compile(r"ASN:0x[0-9a-fA-F]+-0x[0-9a-fA-F]+")


def _app_info(asn: str) -> FrontApp | None:
    try:
        info = subprocess.run(  # nosec B603
            [LSAPPINFO, "info", "-only", "bundleid", "-only", "pid", asn],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    bundle, pid = _BUNDLE.search(info), _PID.search(info)
    return FrontApp(bundle.group(1), int(pid.group(1))) if bundle and pid else None


def running_app(bundle_id: str) -> FrontApp | None:
    """The running instance of ``bundle_id`` (pid), from LaunchServices."""

    try:
        out = subprocess.run(  # nosec B603
            [LSAPPINFO, "find", f"bundleID={bundle_id}"],
            capture_output=True, text=True, timeout=3, check=False,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    asn = _ASN.search(out)
    return _app_info(asn.group(0)) if asn else None


def target_app(exclude: frozenset[str], limit: int = 6) -> FrontApp | None:
    """The front-most visible app that is not Sam itself: when the owner
    talks to Sam, Sam's window may be in front of the app they mean."""

    try:
        order = subprocess.run(  # nosec B603
            [LSAPPINFO, "visibleProcessList"],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    for asn in _ASN.findall(order)[:limit]:
        app = _app_info(asn)
        if app is not None and app.bundle_id not in exclude:
            return app
    return None


def front_window(pid: int) -> WindowInfo | None:
    """The top normal (layer 0) on-screen window of ``pid``."""

    fw = _frameworks()
    cg, cf = fw.cg, fw.cf
    # kCGWindowListOptionOnScreenOnly | kCGWindowListExcludeDesktopElements
    array = cg.CGWindowListCopyWindowInfo(1 | 16, 0)
    if not array:
        return None
    try:
        for index in range(cf.CFArrayGetCount(array)):
            entry = cf.CFArrayGetValueAtIndex(array, index)
            if _number(fw, entry, "kCGWindowOwnerPID") != pid:
                continue
            if _number(fw, entry, "kCGWindowLayer") != 0:
                continue
            rect = CGRect()
            bounds = cf.CFDictionaryGetValue(entry, fw.key("kCGWindowBounds"))
            if not bounds or not cg.CGRectMakeWithDictionaryRepresentation(
                bounds, ctypes.byref(rect)
            ):
                continue
            if rect.size.width < 40 or rect.size.height < 40:
                continue
            window_id = _number(fw, entry, "kCGWindowNumber")
            if window_id is None:
                continue
            return WindowInfo(
                window_id,
                pid,
                rect.origin.x,
                rect.origin.y,
                rect.size.width,
                rect.size.height,
            )
    finally:
        cf.CFRelease(array)
    return None


def _number(fw: _Frameworks, entry: int, key: str) -> int | None:
    value = fw.cf.CFDictionaryGetValue(entry, fw.key(key))
    if not value:
        return None
    out = ctypes.c_int64()
    if not fw.cf.CFNumberGetValue(value, 4, ctypes.byref(out)):  # kCFNumberSInt64Type
        return None
    return int(out.value)


def capture_window(window: WindowInfo) -> Capture | None:
    """One PNG of exactly this window, read into memory; the temporary file
    is deleted before returning. Never persisted, never continuous."""

    folder = Path(tempfile.mkdtemp(prefix="sam-cdi-"))
    target = folder / "w.png"
    try:
        subprocess.run(  # nosec B603
            [
                SCREENCAPTURE,
                "-x",
                "-o",
                f"-l{int(window.window_id)}",
                "-t",
                "png",
                str(target),
            ],
            capture_output=True,
            timeout=10,
            check=False,
        )
        if not target.is_file():
            return None
        png = target.read_bytes()
    except (OSError, subprocess.SubprocessError):
        return None
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    if png[:8] != b"\x89PNG\r\n\x1a\n" or len(png) < 24:
        return None
    width, height = struct.unpack(">II", png[16:24])
    return Capture(png, window, width, height)


# ------------------------------------------------------------------ input


def _post(event: int) -> None:
    fw = _frameworks()
    fw.cg.CGEventPost(0, event)  # kCGHIDEventTap
    fw.cf.CFRelease(event)


def move(x: float, y: float) -> None:
    _post(_frameworks().cg.CGEventCreateMouseEvent(None, 5, CGPoint(x, y), 0))


def click(x: float, y: float, *, button: str = "left", count: int = 1) -> None:
    cg = _frameworks().cg
    down, up, code = (3, 4, 1) if button == "right" else (1, 2, 0)
    move(x, y)
    time.sleep(0.03)
    for n in range(1, max(1, min(count, 2)) + 1):
        for kind in (down, up):
            event = cg.CGEventCreateMouseEvent(None, kind, CGPoint(x, y), code)
            cg.CGEventSetIntegerValueField(event, 1, n)  # kCGMouseEventClickState
            _post(event)
            time.sleep(0.02)


def scroll(lines: int) -> None:
    """Positive scrolls up, negative down (line units, bounded)."""

    lines = max(-30, min(30, int(lines)))
    _post(_frameworks().cg.CGEventCreateScrollWheelEvent2(None, 1, 1, lines, 0, 0))


def type_text(text: str) -> None:
    cg = _frameworks().cg
    for char in text[:MAX_TYPED]:
        units = char.encode("utf-16-le")
        buffer = (ctypes.c_uint16 * (len(units) // 2)).from_buffer_copy(units)
        for down in (True, False):
            event = cg.CGEventCreateKeyboardEvent(None, 0, down)
            cg.CGEventKeyboardSetUnicodeString(event, len(buffer), buffer)
            _post(event)
        time.sleep(_TYPE_DELAY)


def shortcut(modifiers: tuple[str, ...], key: str) -> None:
    cg = _frameworks().cg
    flags = 0
    for modifier in modifiers:
        flags |= MODIFIER_FLAGS[modifier]
    code = KEYCODES[key]
    for down in (True, False):
        event = cg.CGEventCreateKeyboardEvent(None, code, down)
        cg.CGEventSetFlags(event, flags)
        _post(event)
        time.sleep(0.02)


def available() -> bool:
    return sys.platform == "darwin" and os.path.exists(LSAPPINFO)


__all__ = [
    "KEYCODES",
    "MAX_TYPED",
    "MODIFIER_FLAGS",
    "Capture",
    "FrontApp",
    "WindowInfo",
    "accessibility_granted",
    "available",
    "capture_window",
    "click",
    "front_app",
    "front_window",
    "move",
    "screen_capture_granted",
    "scroll",
    "shortcut",
    "type_text",
]


_BUNDLE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.\-]{1,200}$")


class MacInput:
    """The executor's bounded primitives as one object (swappable in tests)."""

    accessibility_granted = staticmethod(accessibility_granted)
    screen_capture_granted = staticmethod(screen_capture_granted)
    front_window = staticmethod(front_window)
    capture_window = staticmethod(capture_window)
    scroll = staticmethod(scroll)
    type_text = staticmethod(type_text)
    shortcut = staticmethod(shortcut)
    click = staticmethod(click)

    @staticmethod
    def has_window(bundle_id: str, wait: float = 3.0) -> bool:
        """Verifier for "open X in <app>": the app shows a focused window
        within ``wait`` seconds (needs Accessibility)."""

        from sam.cdi import windows

        deadline = time.monotonic() + wait
        while time.monotonic() < deadline:
            app = running_app(bundle_id)
            if app is not None and windows.window_frame(app.pid) is not None:
                return True
            time.sleep(0.25)
        return False

    @staticmethod
    def window_frame(pid: int) -> object:
        from sam.cdi import windows

        return windows.window_frame(pid)

    @staticmethod
    def screen_frame(near: object = None) -> object:
        from sam.cdi import windows

        return windows.screen_frame(near)  # type: ignore[arg-type]

    @staticmethod
    def set_window(pid: int, frame: object) -> object:
        from sam.cdi import windows

        return windows.apply(pid, frame)  # type: ignore[arg-type]

    @staticmethod
    def target_app(exclude: frozenset[str]) -> FrontApp | None:
        return target_app(exclude)

    @staticmethod
    def running(bundle_id: str) -> FrontApp | None:
        return running_app(bundle_id)

    # ---- structured UI (Accessibility) of ONE allowed app's own window ----

    @staticmethod
    def ui_snapshot(pid: int) -> list[Any]:
        from sam.cdi import ax

        with ax.session(pid) as s:
            return list(s.snapshot())

    @staticmethod
    def ui_signature(pid: int) -> str:
        from sam.cdi import ax

        with ax.session(pid) as s:
            elements = s.snapshot()
            focused = s.focused_text() or ""
            return ax.signature(elements) + ":" + str(len(focused))

    @staticmethod
    def ui_press(pid: int, query: str, *, play: bool = False) -> str | None:
        """Press the element ``query`` names (or a result's Play button);
        returns its label, or None when nothing matched or it refused."""

        from sam.cdi import ax

        with ax.session(pid) as s:
            elements = s.snapshot()
            target = (
                ax.play_button(elements, query) if play else ax.best_match(elements, query)
            )
            if target is None:
                field = None if play else ax.best_match(elements, query, ax.FIELDS)
                if field is not None and s.focus(field):
                    return field.label or field.role
                return None
            return (target.label or target.role) if s.press(target) else None

    @staticmethod
    def ui_has(pid: int, query: str, *, play: bool = False) -> bool:
        from sam.cdi import ax

        with ax.session(pid) as s:
            elements = s.snapshot()
            if play:
                return ax.play_button(elements, query) is not None
            return (
                ax.best_match(elements, query) is not None
                or ax.best_match(elements, query, ax.FIELDS) is not None
            )

    @staticmethod
    def focused_text(pid: int) -> str | None:
        from sam.cdi import ax

        with ax.session(pid) as s:
            return s.focused_text()

    @staticmethod
    def focused_secure(pid: int) -> bool:
        from sam.cdi import ax

        with ax.session(pid) as s:
            return s.focused_secure()

    @staticmethod
    def window_title(pid: int) -> str:
        from sam.cdi import ax

        with ax.session(pid) as s:
            window = s.window()
            return s._text(window, "AXTitle") if window else ""

    @staticmethod
    def activate(bundle_id: str) -> None:
        if not _BUNDLE_ID.match(bundle_id):
            raise ValueError("bad bundle id")
        subprocess.run(  # nosec B603
            ["/usr/bin/open", "-b", bundle_id],
            capture_output=True,
            timeout=10,
            check=False,
        )
        time.sleep(0.4)
