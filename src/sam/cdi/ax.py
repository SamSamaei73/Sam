"""Bounded Accessibility (AX) inspection and actions for ONE allowed app.

Structured UI control before pixels: read a bounded snapshot of an allowed
app's own window tree (role, title, description, a short value, frame),
press a button, focus or fill a text field, and read a field back to VERIFY
what was typed. Every call targets a single pid that CDI resolved from an
owner-allowed app; secure (password) fields are never read or written;
nothing is persisted. Chromium/Electron apps (Spotify, VS Code) expose their
tree only after ``AXManualAccessibility`` is set on the app element, which
changes nothing visible.
"""

from __future__ import annotations

import ctypes
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass

MAX_NODES = 1500
MAX_DEPTH = 40
MAX_TEXT = 200
SECURE_ROLES = frozenset({"AXSecureTextField"})
TEXT_ROLES = frozenset({"AXTextField", "AXTextArea", "AXComboBox", "AXSearchField"})

_vp = ctypes.c_void_p


@dataclass(frozen=True)
class UiElement:
    index: int
    role: str
    subrole: str
    title: str
    description: str
    value: str
    x: float
    y: float
    width: float
    height: float
    depth: int

    @property
    def label(self) -> str:
        return " ".join(p for p in (self.title, self.description) if p).strip()

    @property
    def secure(self) -> bool:
        return self.role in SECURE_ROLES or self.subrole == "AXSecureTextField"


class _Point(ctypes.Structure):
    _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]


class _Size(ctypes.Structure):
    _fields_ = [("width", ctypes.c_double), ("height", ctypes.c_double)]


class _Lib:
    def __init__(self) -> None:
        ax = ctypes.CDLL(
            "/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices"
        )
        cf = ctypes.CDLL(
            "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation"
        )
        ax.AXUIElementCreateApplication.restype = _vp
        ax.AXUIElementCreateApplication.argtypes = [ctypes.c_int]
        ax.AXUIElementCopyAttributeValue.restype = ctypes.c_int32
        ax.AXUIElementCopyAttributeValue.argtypes = [_vp, _vp, ctypes.POINTER(_vp)]
        ax.AXUIElementSetAttributeValue.restype = ctypes.c_int32
        ax.AXUIElementSetAttributeValue.argtypes = [_vp, _vp, _vp]
        ax.AXUIElementPerformAction.restype = ctypes.c_int32
        ax.AXUIElementPerformAction.argtypes = [_vp, _vp]
        ax.AXUIElementSetMessagingTimeout.restype = ctypes.c_int32
        ax.AXUIElementSetMessagingTimeout.argtypes = [_vp, ctypes.c_float]
        ax.AXValueGetValue.restype = ctypes.c_bool
        ax.AXValueGetValue.argtypes = [_vp, ctypes.c_int, _vp]
        ax.AXIsProcessTrusted.restype = ctypes.c_bool
        cf.CFRelease.argtypes = [_vp]
        cf.CFRetain.argtypes = [_vp]
        cf.CFRetain.restype = _vp
        cf.CFGetTypeID.argtypes = [_vp]
        cf.CFGetTypeID.restype = ctypes.c_ulong
        cf.CFStringGetTypeID.restype = ctypes.c_ulong
        cf.CFArrayGetTypeID.restype = ctypes.c_ulong
        cf.CFArrayGetCount.argtypes = [_vp]
        cf.CFArrayGetCount.restype = ctypes.c_long
        cf.CFArrayGetValueAtIndex.argtypes = [_vp, ctypes.c_long]
        cf.CFArrayGetValueAtIndex.restype = _vp
        cf.CFStringCreateWithCString.restype = _vp
        cf.CFStringCreateWithCString.argtypes = [_vp, ctypes.c_char_p, ctypes.c_uint32]
        cf.CFStringGetLength.argtypes = [_vp]
        cf.CFStringGetLength.restype = ctypes.c_long
        cf.CFStringGetCString.argtypes = [
            _vp,
            ctypes.c_char_p,
            ctypes.c_long,
            ctypes.c_uint32,
        ]
        cf.CFStringGetCString.restype = ctypes.c_bool
        self.ax, self.cf = ax, cf
        self.true = _vp.in_dll(cf, "kCFBooleanTrue")
        self.string_type = cf.CFStringGetTypeID()
        self.array_type = cf.CFArrayGetTypeID()
        self._names: dict[str, int] = {}

    def name(self, text: str) -> int:
        if text not in self._names:
            self._names[text] = self.cf.CFStringCreateWithCString(
                None, text.encode(), 0x08000100
            )
        return self._names[text]

    def string(self, ref: int | None) -> str | None:
        if not ref or self.cf.CFGetTypeID(ref) != self.string_type:
            return None
        length = self.cf.CFStringGetLength(ref)
        size = length * 4 + 1
        buffer = ctypes.create_string_buffer(size)
        if not self.cf.CFStringGetCString(ref, buffer, size, 0x08000100):
            return None
        return buffer.value.decode("utf-8", "replace")


_lib: _Lib | None = None


def _l() -> _Lib:
    global _lib
    if sys.platform != "darwin":
        raise OSError("macOS only")
    if _lib is None:
        _lib = _Lib()
    return _lib


def trusted() -> bool:
    try:
        return bool(_l().ax.AXIsProcessTrusted())
    except OSError:
        return False


class AxSession:
    """Holds retained element refs for one bounded inspection; released on
    exit. Indexes are only meaningful inside the session that produced them."""

    def __init__(self, pid: int) -> None:
        self._lib = _l()
        self._refs: list[int] = []
        app = self._lib.ax.AXUIElementCreateApplication(pid)
        if not app:
            raise OSError("no application element")
        self._app = app
        self._lib.ax.AXUIElementSetMessagingTimeout(app, ctypes.c_float(1.5))
        # Chromium/Electron: expose the web content tree (invisible change).
        self._lib.ax.AXUIElementSetAttributeValue(
            app, self._lib.name("AXManualAccessibility"), self._lib.true
        )
        self.elements: list[UiElement] = []

    def close(self) -> None:
        for ref in self._refs:
            self._lib.cf.CFRelease(ref)
        self._refs.clear()
        self._lib.cf.CFRelease(self._app)

    # ---------------------------------------------------------- reading

    def _copy(self, element: int, attr: str) -> int | None:
        out = _vp()
        err = self._lib.ax.AXUIElementCopyAttributeValue(
            element, self._lib.name(attr), ctypes.byref(out)
        )
        return out.value if err == 0 and out.value else None

    def _text(self, element: int, attr: str) -> str:
        ref = self._copy(element, attr)
        if ref is None:
            return ""
        try:
            return (self._lib.string(ref) or "")[:MAX_TEXT]
        finally:
            self._lib.cf.CFRelease(ref)

    def _frame(self, element: int) -> tuple[float, float, float, float]:
        point, size = _Point(), _Size()
        for attr, kind, target in (("AXPosition", 1, point), ("AXSize", 2, size)):
            ref = self._copy(element, attr)
            if ref is None:
                return (0.0, 0.0, 0.0, 0.0)
            try:
                self._lib.ax.AXValueGetValue(ref, kind, ctypes.byref(target))
            finally:
                self._lib.cf.CFRelease(ref)
        return (point.x, point.y, size.width, size.height)

    def _children(self, element: int) -> list[int]:
        array = self._copy(element, "AXChildren")
        if array is None:
            return []
        try:
            if self._lib.cf.CFGetTypeID(array) != self._lib.array_type:
                return []
            count = min(self._lib.cf.CFArrayGetCount(array), MAX_NODES)
            kids = []
            for i in range(count):
                child = self._lib.cf.CFArrayGetValueAtIndex(array, i)
                if child:
                    kids.append(self._lib.cf.CFRetain(child))
            return kids
        finally:
            self._lib.cf.CFRelease(array)

    def window(self) -> int | None:
        for attr in ("AXFocusedWindow", "AXMainWindow"):
            ref = self._copy(self._app, attr)
            if ref is not None:
                self._refs.append(ref)
                return ref
        return None

    def snapshot(self, root: int | None = None) -> list[UiElement]:
        """Breadth-first, bounded: at most MAX_NODES elements."""

        start = root if root is not None else self.window()
        if start is None:
            return []
        self.elements = []
        self._handles: list[int] = []
        queue: list[tuple[int, int]] = [(start, 0)]
        while queue and len(self.elements) < MAX_NODES:
            element, depth = queue.pop(0)
            role = self._text(element, "AXRole")
            subrole = self._text(element, "AXSubrole")
            secure = role in SECURE_ROLES or subrole == "AXSecureTextField"
            value = "" if secure else self._text(element, "AXValue")
            x, y, w, h = self._frame(element)
            self.elements.append(
                UiElement(
                    len(self.elements),
                    role,
                    subrole,
                    self._text(element, "AXTitle"),
                    self._text(element, "AXDescription"),
                    value,
                    x,
                    y,
                    w,
                    h,
                    depth,
                )
            )
            self._handles.append(element)
            if depth < MAX_DEPTH:
                for child in self._children(element):
                    self._refs.append(child)
                    queue.append((child, depth + 1))
        return self.elements

    def find(self, predicate: Callable[[UiElement], bool]) -> UiElement | None:
        return next((e for e in self.elements if predicate(e)), None)

    # ---------------------------------------------------------- acting

    def _handle(self, element: UiElement) -> int:
        return self._handles[element.index]

    def press(self, element: UiElement) -> bool:
        if element.secure:
            return False
        err = self._lib.ax.AXUIElementPerformAction(
            self._handle(element), self._lib.name("AXPress")
        )
        return bool(err == 0)

    def focus(self, element: UiElement) -> bool:
        if element.secure:
            return False
        err = self._lib.ax.AXUIElementSetAttributeValue(
            self._handle(element), self._lib.name("AXFocused"), self._lib.true
        )
        return bool(err == 0)

    def set_text(self, element: UiElement, text: str) -> bool:
        if element.secure or element.role not in TEXT_ROLES:
            return False
        value = self._lib.cf.CFStringCreateWithCString(None, text.encode(), 0x08000100)
        try:
            err = self._lib.ax.AXUIElementSetAttributeValue(
                self._handle(element), self._lib.name("AXValue"), value
            )
            return bool(err == 0)
        finally:
            self._lib.cf.CFRelease(value)

    def read_value(self, element: UiElement) -> str | None:
        if element.secure:
            return None
        ref = self._copy(self._handle(element), "AXValue")
        if ref is None:
            return None
        try:
            return self._lib.string(ref)
        finally:
            self._lib.cf.CFRelease(ref)

    def focused_text(self) -> str | None:
        """The focused field's text (to verify typing); never a secure field."""

        ref = self._copy(self._app, "AXFocusedUIElement")
        if ref is None:
            return None
        self._refs.append(ref)
        role = self._text(ref, "AXRole")
        subrole = self._text(ref, "AXSubrole")
        if role in SECURE_ROLES or subrole == "AXSecureTextField":
            return None
        value = self._copy(ref, "AXValue")
        if value is None:
            return None
        try:
            return self._lib.string(value)
        finally:
            self._lib.cf.CFRelease(value)

    def focused_secure(self) -> bool:
        ref = self._copy(self._app, "AXFocusedUIElement")
        if ref is None:
            return False
        self._refs.append(ref)
        role = self._text(ref, "AXRole")
        return bool(
            role in SECURE_ROLES or self._text(ref, "AXSubrole") == "AXSecureTextField"
        )


PRESSABLE = frozenset({
    "AXButton", "AXMenuItem", "AXMenuButton", "AXRadioButton", "AXCheckBox", "AXLink",
    "AXPopUpButton", "AXTab", "AXCell", "AXRow", "AXDisclosureTriangle", "AXMenuBarItem",
})  # fmt: skip
FIELDS = TEXT_ROLES


def _norm(text: str) -> str:
    return " ".join("".join(c.lower() if c.isalnum() else " " for c in text).split())


def best_match(
    elements: list[UiElement], query: str, roles: frozenset[str] = PRESSABLE
) -> UiElement | None:
    """The element a phrase most plausibly names: exact label, then a label
    that starts with / contains every word. Secure fields never match."""

    want = _norm(query)
    words = want.split()
    if not words:
        return None
    best: tuple[int, UiElement] | None = None
    for e in elements:
        if e.secure or e.role not in roles or e.width <= 0 or e.height <= 0:
            continue
        label = _norm(e.label or e.value)
        if not label:
            continue
        if label == want:
            score = 100
        elif label.startswith(want):
            score = 80
        elif all(w in label.split() for w in words):
            score = 60 - min(30, len(label.split()) - len(words))
        else:
            continue
        if best is None or score > best[0]:
            best = (score, e)
    return best[1] if best else None


def play_button(elements: list[UiElement], query: str) -> UiElement | None:
    """Spotify-style result "Play <name>" button, preferring one naming the
    query (top result), else the first play button in the results."""

    words = _norm(query).split()
    plays = [
        e
        for e in elements
        if e.role == "AXButton" and _norm(e.label).startswith("play ") and e.width > 0
    ]
    named = [
        e for e in plays if words and all(w in _norm(e.label).split() for w in words)
    ]
    found = named or plays
    return found[0] if found else None


def signature(elements: list[UiElement]) -> str:
    """A compact fingerprint of what the window shows (to verify change)."""

    import hashlib

    digest = hashlib.sha256()
    for e in elements[:600]:
        digest.update(f"{e.role}|{e.label}|{e.value[:40]}|{int(e.width)}|".encode())
    return digest.hexdigest()[:24]


@contextmanager
def session(pid: int) -> Iterator[AxSession]:
    s = AxSession(pid)
    try:
        yield s
    finally:
        s.close()


def wait_for(
    pid: int,
    predicate: Callable[[UiElement], bool],
    *,
    timeout: float = 6.0,
    interval: float = 0.4,
    sleep: Callable[[float], None] = time.sleep,
) -> bool:
    """Poll the allowed app's window until an element matches (bounded)."""

    deadline = time.monotonic() + timeout
    while True:
        with session(pid) as s:
            s.snapshot()
            if s.find(predicate) is not None:
                return True
        if time.monotonic() >= deadline:
            return False
        sleep(interval)


__all__ = [
    "FIELDS",
    "PRESSABLE",
    "AxSession",
    "best_match",
    "play_button",
    "signature",
    "SECURE_ROLES",
    "TEXT_ROLES",
    "UiElement",
    "session",
    "trusted",
    "wait_for",
]
