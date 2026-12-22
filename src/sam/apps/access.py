"""The owner's per-application decisions and named places (durable).

``allowed``: Sam may launch and open things in the app without asking again.
``confirm``: every action needs the owner's confirmation. No row: NOT
ALLOWED. Only owner-bound Desktop routes write here. The PermissionEngine
grants are rebuilt from these rows; nothing else creates an APPLICATION grant.
Places are folders the owner named ("Sam project") so Sam can open them.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, Protocol

from sam.apps.catalog import BUNDLE_ID
from sam.storage.database import Database

AccessState = Literal["allowed", "confirm"]
MAX_PLACES = 50


def valid_place(path: str) -> Path | None:
    """An existing folder inside the home folder, not hidden, not ~/Library."""

    try:
        resolved = Path(path).expanduser().resolve(strict=True)
    except (OSError, RuntimeError):
        return None
    home = Path.home().resolve()
    if not resolved.is_dir() or home not in (resolved, *resolved.parents):
        return None
    relative = resolved.relative_to(home).parts
    if any(part.startswith(".") for part in relative) or relative[:1] == ("Library",):
        return None
    if any(Path(part).suffix.lower() in _PACKAGE_SUFFIXES for part in relative):
        return None  # a bundle "folder" opened by Finder would LAUNCH
    return resolved


_PACKAGE_SUFFIXES = frozenset(
    {
        ".app",
        ".bundle",
        ".framework",
        ".plugin",
        ".pkg",
        ".mpkg",
        ".workflow",
        ".action",
        ".prefpane",
        ".kext",
        ".appex",
        ".xpc",
        ".saver",
        ".qlgenerator",
    }
)


# A default folder the owner removed is remembered with this marker (never a
# real path: real ones are absolute), so "Remove" / "Revoke all" really
# revoke Desktop, Documents and Downloads too.
REMOVED = "(removed)"


def _merge(stored: dict[str, str]) -> dict[str, str]:
    merged = {**default_places(), **stored}
    return {n: p for n, p in merged.items() if p != REMOVED}


def default_places() -> dict[str, str]:
    home = Path.home()
    return {
        name: str(home / name)
        for name in ("Desktop", "Documents", "Downloads")
        if (home / name).is_dir()
    }


class AppAccessStore(Protocol):
    def states(self) -> dict[str, AccessState]: ...
    def set_state(self, bundle_id: str, state: AccessState | None) -> None: ...
    def places(self) -> dict[str, str]: ...
    def set_place(self, name: str, path: str | None) -> None: ...


def _check(bundle_id: str, state: str | None) -> None:
    if not BUNDLE_ID.fullmatch(bundle_id) or state not in (None, "allowed", "confirm"):
        raise ValueError("invalid application access")


def _check_place(name: str) -> None:
    if not 0 < len(name.strip()) <= 60 or any(c in name for c in "/\\\n\r\t"):
        raise ValueError("invalid place name")


class InMemoryAppAccessStore:
    def __init__(self) -> None:
        self._states: dict[str, AccessState] = {}
        self._places: dict[str, str] = {}

    def states(self) -> dict[str, AccessState]:
        return dict(self._states)

    def set_state(self, bundle_id: str, state: AccessState | None) -> None:
        _check(bundle_id, state)
        if state is None:
            self._states.pop(bundle_id, None)
        else:
            self._states[bundle_id] = state

    def places(self) -> dict[str, str]:
        return _merge(self._places)

    def set_place(self, name: str, path: str | None) -> None:
        _check_place(name)
        if path is None:
            if name in default_places():
                self._places[name] = REMOVED
            else:
                self._places.pop(name, None)
            return
        if len(self._places) >= MAX_PLACES:
            raise ValueError("too many places")
        self._places[name.strip()] = path


class SQLiteAppAccessStore:
    def __init__(self, db: Database) -> None:
        self._db = db

    def states(self) -> dict[str, AccessState]:
        out: dict[str, AccessState] = {}
        for bundle_id, state in self._db.query(
            "SELECT bundle_id, state FROM app_access"
        ):
            if state == "allowed" or state == "confirm":
                out[str(bundle_id)] = state
        return out

    def set_state(self, bundle_id: str, state: AccessState | None) -> None:
        _check(bundle_id, state)
        if state is None:
            self._db.execute("DELETE FROM app_access WHERE bundle_id = ?", (bundle_id,))
            return
        self._db.execute(
            "INSERT INTO app_access (bundle_id, state, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(bundle_id) DO UPDATE SET state = excluded.state, "
            "updated_at = excluded.updated_at",
            (bundle_id, state, datetime.now(UTC).isoformat()),
        )

    def places(self) -> dict[str, str]:
        rows = self._db.query("SELECT name, path FROM app_places")
        return _merge({str(n): str(p) for n, p in rows})

    def set_place(self, name: str, path: str | None) -> None:
        _check_place(name)
        if path is None:
            if name in default_places():
                path = REMOVED  # remembered, so the default stays revoked
            else:
                self._db.execute("DELETE FROM app_places WHERE name = ?", (name,))
                return
        self._db.execute(
            "INSERT INTO app_places (name, path, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(name) DO UPDATE SET path = excluded.path, "
            "updated_at = excluded.updated_at",
            (name.strip(), path, datetime.now(UTC).isoformat()),
        )


__all__ = [
    "AccessState",
    "AppAccessStore",
    "InMemoryAppAccessStore",
    "SQLiteAppAccessStore",
    "default_places",
    "valid_place",
]
