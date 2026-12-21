"""Bounded window control for CDI (move / resize / center).

macOS Accessibility (AXUIElement) on the FOCUSED window of ONE owner-allowed
app, chosen by the router after PermissionEngine allowed the action. The new
frame is computed here from a small fixed vocabulary and is always clamped
to the visible display, so no request can push a window off screen or make
it absurdly small. Sam's own windows are never a target: the router picks
the target with Sam excluded, and ``apply`` refuses Sam's pid as well.
"""

from __future__ import annotations

import ctypes
import os
import sys
from dataclasses import dataclass

MIN_WIDTH = 320.0
MIN_HEIGHT = 220.0
MENU_BAR = 30.0  # keep windows below the menu bar

WINDOW_OPS = (
    "center",
    "left",
    "right",
    "up",
    "down",
    "left_half",
    "right_half",
    "bigger",
    "smaller",
    "fill",
    "size",
)


@dataclass(frozen=True)
class Frame:
    x: float
    y: float
    width: float
    height: float


def plan_frame(
    op: str, window: Frame, screen: Frame, size: tuple[int, int] | None = None
) -> Frame | None:
    """The new window frame for ``op``, clamped to ``screen``; None = refuse."""

    top = screen.y + MENU_BAR
    area = Frame(screen.x, top, screen.width, screen.height - MENU_BAR)
    w, h = window.width, window.height
    x, y = window.x, window.y
    if op == "center":
        x = area.x + (area.width - w) / 2
        y = area.y + (area.height - h) / 2
    elif op == "left":
        x = area.x
    elif op == "right":
        x = area.x + area.width - w
    elif op == "up":
        y = area.y
    elif op == "down":
        y = area.y + area.height - h
    elif op in ("left_half", "right_half"):
        w, h, y = area.width / 2, area.height, area.y
        x = area.x if op == "left_half" else area.x + area.width / 2
    elif op in ("bigger", "smaller"):
        factor = 1.2 if op == "bigger" else 1 / 1.2
        cx, cy = x + w / 2, y + h / 2
        w, h = w * factor, h * factor
        x, y = cx - w / 2, cy - h / 2
    elif op == "fill":
        x, y, w, h = area.x, area.y, area.width, area.height
    elif op == "size":
        if size is None:
            return None
        w, h = float(size[0]), float(size[1])
    else:
        return None
    w = min(max(w, MIN_WIDTH), area.width)
    h = min(max(h, MIN_HEIGHT), area.height)
    x = min(max(x, area.x), area.x + area.width - w)
    y = min(max(y, area.y), area.y + area.height - h)
    return Frame(round(x), round(y), round(w), round(h))


# ------------------------------------------------------------ AX bridge

_K_POINT, _K_SIZE = 1, 2  # kAXValueCGPointType, kAXValueCGSizeType


class _Point(ctypes.Structure):
    _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]


class _Size(ctypes.Structure):
    _fields_ = [("width", ctypes.c_double), ("height", ctypes.c_double)]


class _Rect(ctypes.Structure):
    _fields_ = [("origin", _Point), ("size", _Size)]


class _AX:
    def __init__(self) -> None:
        ax = ctypes.CDLL(
            "/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices"
        )
        cf = ctypes.CDLL(
            "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation"
        )
        vp = ctypes.c_void_p
        ax.AXUIElementCreateApplication.restype = vp
        ax.AXUIElementCreateApplication.argtypes = [ctypes.c_int]
        ax.AXUIElementCopyAttributeValue.restype = ctypes.c_int32
        ax.AXUIElementCopyAttributeValue.argtypes = [vp, vp, ctypes.POINTER(vp)]
        ax.AXUIElementSetAttributeValue.restype = ctypes.c_int32
        ax.AXUIElementSetAttributeValue.argtypes = [vp, vp, vp]
        ax.AXValueCreate.restype = vp
        ax.AXValueCreate.argtypes = [ctypes.c_int, vp]
        ax.AXValueGetValue.restype = ctypes.c_bool
        ax.AXValueGetValue.argtypes = [vp, ctypes.c_int, vp]
        ax.CGMainDisplayID.restype = ctypes.c_uint32
        ax.CGDisplayBounds.restype = _Rect
        ax.CGDisplayBounds.argtypes = [ctypes.c_uint32]
        ax.CGGetDisplaysWithPoint.restype = ctypes.c_int32
        ax.CGGetDisplaysWithPoint.argtypes = [
            _Point,
            ctypes.c_uint32,
            ctypes.POINTER(ctypes.c_uint32),
            ctypes.POINTER(ctypes.c_uint32),
        ]
        cf.CFRelease.argtypes = [vp]
        cf.CFStringCreateWithCString.restype = vp
        cf.CFStringCreateWithCString.argtypes = [vp, ctypes.c_char_p, ctypes.c_uint32]
        self.ax, self.cf = ax, cf
        self._names: dict[str, int] = {}

    def name(self, text: str) -> int:
        if text not in self._names:
            self._names[text] = self.cf.CFStringCreateWithCString(
                None, text.encode(), 0x08000100
            )
        return self._names[text]


_ax: _AX | None = None


def _bridge() -> _AX:
    global _ax
    if sys.platform != "darwin":
        raise OSError("macOS only")
    if _ax is None:
        _ax = _AX()
    return _ax


def _focused_window(b: _AX, pid: int) -> int | None:
    app = b.ax.AXUIElementCreateApplication(pid)
    if not app:
        return None
    try:
        out = ctypes.c_void_p()
        err = b.ax.AXUIElementCopyAttributeValue(
            app, b.name("AXFocusedWindow"), ctypes.byref(out)
        )
        return out.value if err == 0 and out.value else None
    finally:
        b.cf.CFRelease(app)


def _read(b: _AX, window: int) -> Frame | None:
    point, size = _Point(), _Size()
    for attr, kind, target in (
        ("AXPosition", _K_POINT, point),
        ("AXSize", _K_SIZE, size),
    ):
        out = ctypes.c_void_p()
        if b.ax.AXUIElementCopyAttributeValue(window, b.name(attr), ctypes.byref(out)):
            return None
        try:
            if not b.ax.AXValueGetValue(out, kind, ctypes.byref(target)):
                return None
        finally:
            b.cf.CFRelease(out)
    return Frame(point.x, point.y, size.width, size.height)


def _write(b: _AX, window: int, attr: str, kind: int, value: ctypes.Structure) -> bool:
    ref = b.ax.AXValueCreate(kind, ctypes.byref(value))
    if not ref:
        return False
    try:
        return bool(b.ax.AXUIElementSetAttributeValue(window, b.name(attr), ref) == 0)
    finally:
        b.cf.CFRelease(ref)


def screen_frame(near: Frame | None = None) -> Frame:
    """The display holding the centre of ``near`` (else the main display)."""

    b = _bridge()
    display = b.ax.CGMainDisplayID()
    if near is not None:
        found, count = ctypes.c_uint32(), ctypes.c_uint32()
        centre = _Point(near.x + near.width / 2, near.y + near.height / 2)
        if (
            b.ax.CGGetDisplaysWithPoint(centre, 1, ctypes.byref(found), ctypes.byref(count))
            == 0
            and count.value
        ):
            display = found.value
    r = b.ax.CGDisplayBounds(display)
    return Frame(r.origin.x, r.origin.y, r.size.width, r.size.height)


def window_frame(pid: int) -> Frame | None:
    b = _bridge()
    window = _focused_window(b, pid)
    if window is None:
        return None
    try:
        return _read(b, window)
    finally:
        b.cf.CFRelease(window)


def apply(pid: int, frame: Frame) -> Frame | None:
    """Set the focused window's frame; returns the frame READ BACK (the
    verifier compares it), or None when the app refused."""

    if pid == os.getpid() or pid == os.getppid():
        return None  # never Sam's own windows
    b = _bridge()
    window = _focused_window(b, pid)
    if window is None:
        return None
    try:
        # Size first, then position, then size again: some apps clamp the
        # size against the current position.
        size = _Size(frame.width, frame.height)
        _write(b, window, "AXSize", _K_SIZE, size)
        _write(b, window, "AXPosition", _K_POINT, _Point(frame.x, frame.y))
        _write(b, window, "AXSize", _K_SIZE, size)
        return _read(b, window)
    finally:
        b.cf.CFRelease(window)


def close_enough(a: Frame, b: Frame, tolerance: float = 24.0) -> bool:
    return all(
        abs(p - q) <= tolerance
        for p, q in ((a.x, b.x), (a.y, b.y), (a.width, b.width), (a.height, b.height))
    )


__all__ = [
    "WINDOW_OPS",
    "Frame",
    "apply",
    "close_enough",
    "plan_frame",
    "screen_frame",
    "window_frame",
]
