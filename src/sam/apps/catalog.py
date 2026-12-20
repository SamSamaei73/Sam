"""Discover installed Mac applications, without scanning the disk.

Only the standard application folders are listed: ``/Applications``,
``/Applications/Utilities``, ``/System/Applications`` (+ ``Utilities``) and
``~/Applications``. Each ``.app`` bundle's ``Info.plist`` is read for its
bundle id and name. Nothing is opened, run or followed beyond that.
"""

from __future__ import annotations

import plistlib
import re
import time
from dataclasses import dataclass
from pathlib import Path

BUNDLE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.\-]{1,154}$")
MAX_APPS = 600


def app_roots() -> tuple[Path, ...]:
    home = Path.home()
    return (
        Path("/Applications"),
        Path("/Applications/Utilities"),
        Path("/System/Applications"),
        Path("/System/Applications/Utilities"),
        home / "Applications",
    )


# Finder is not in an application folder; it is always discoverable.
_FINDER = ("com.apple.finder", "Finder", "/System/Library/CoreServices/Finder.app")


@dataclass(frozen=True)
class AppInfo:
    bundle_id: str
    name: str
    path: str


def _read(bundle: Path) -> AppInfo | None:
    plist = bundle / "Contents" / "Info.plist"
    try:
        if plist.stat().st_size > 2_000_000:
            return None
        with plist.open("rb") as handle:
            info = plistlib.load(handle)
    except (OSError, plistlib.InvalidFileException, ValueError):
        return None
    bundle_id = info.get("CFBundleIdentifier")
    # Finder shows an app by its bundle's file name ("Visual Studio Code",
    # whose CFBundleName is just "Code"), so that name comes first.
    name = bundle.stem or info.get("CFBundleDisplayName") or info.get("CFBundleName")
    if not isinstance(bundle_id, str) or not BUNDLE_ID.fullmatch(bundle_id):
        return None
    if not isinstance(name, str) or not 0 < len(name) <= 120:
        name = bundle.stem
    return AppInfo(bundle_id, name.strip(), str(bundle))


def _system_link(entry: Path) -> bool:
    """A symlinked bundle counts only when it points into the read-only,
    OS-sealed system volume (macOS ships Safari this way via Cryptexes)."""

    try:
        target = entry.resolve(strict=True)
    except OSError:
        return False
    return target.parts[:2] == ("/", "System") and target.suffix == ".app"


class AppCatalog:
    """Cached listing of installed apps (refreshed at most every 60 s)."""

    def __init__(self, roots: tuple[Path, ...] | None = None) -> None:
        self._roots = roots
        self._apps: dict[str, AppInfo] = {}
        self._at = 0.0

    def apps(self, *, refresh: bool = False) -> dict[str, AppInfo]:
        if not refresh and self._apps and time.monotonic() - self._at < 60:
            return self._apps
        found: dict[str, AppInfo] = {}
        if self._roots is None:
            found[_FINDER[0]] = AppInfo(*_FINDER)
        for root in self._roots if self._roots is not None else app_roots():
            try:
                entries = sorted(root.iterdir())
            except OSError:
                continue
            for entry in entries:
                if len(found) >= MAX_APPS:
                    break
                if entry.suffix != ".app" or not entry.is_dir():
                    continue
                if entry.is_symlink() and not _system_link(entry):
                    continue
                app = _read(entry)
                if app is not None and app.bundle_id not in found:
                    found[app.bundle_id] = app
        self._apps, self._at = found, time.monotonic()
        return found

    def get(self, bundle_id: str) -> AppInfo | None:
        return self.apps().get(bundle_id)


__all__ = ["BUNDLE_ID", "AppCatalog", "AppInfo", "app_roots"]
