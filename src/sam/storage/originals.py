"""Sam-owned copies of the original documents the owner imported.

Import COPIES the bytes into ``<data dir>/knowledge/files/`` (directory
``0700``, files ``0600``), so Sam never depends on ``~/Downloads``, the Desktop
or any other source path after a successful import. The webview hands the
backend bytes, never a path: Sam cannot touch, move or delete the owner's
original file, and deleting a document from Sam removes only Sam's copy.

* Atomic: bytes go to a private temporary file in the same directory, are
  fsynced, then ``os.replace``-d into place (and the directory fsynced). A
  crash leaves either no file or the complete file, never a partial one.
* Names are ``<resource_id>.<ext>`` with a fixed extension per type: the
  owner's file name lives only in the database, never in a path.
* ``sweep`` removes files whose resource no longer exists (an interrupted
  delete) and temporary leftovers, so nothing outlives its document.
* No content is ever logged, executed or sent anywhere.
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterable
from pathlib import Path

from sam.storage.paths import FILE_MODE, ensure_private_dir

_EXTENSIONS = {
    "pdf": "pdf",
    "docx": "docx",
    "txt": "txt",
    "markdown": "md",
    "json": "json",
    "csv": "csv",
}
_RESOURCE_ID = re.compile(r"^[A-Za-z0-9_-]{1,100}$")
_TMP_PREFIX = ".incoming-"


class SamOriginalFiles:
    def __init__(self, root: Path) -> None:
        self._root = ensure_private_dir(root)

    @property
    def root(self) -> Path:
        return self._root

    def _path(self, resource_id: str, resource_type: str) -> Path:
        if not _RESOURCE_ID.fullmatch(resource_id):
            raise ValueError("invalid resource id")
        extension = _EXTENSIONS.get(resource_type, "bin")
        return self._root / f"{resource_id}.{extension}"

    def put(self, resource_id: str, resource_type: str, content: bytes) -> Path:
        target = self._path(resource_id, resource_type)
        temporary = self._root / f"{_TMP_PREFIX}{resource_id}"
        flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(temporary, flags, FILE_MODE)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, target)
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
        self._sync_dir()
        return target

    def find(self, resource_id: str) -> Path | None:
        if not _RESOURCE_ID.fullmatch(resource_id):
            return None
        for extension in (*_EXTENSIONS.values(), "bin"):
            candidate = self._root / f"{resource_id}.{extension}"
            if candidate.is_file() and not candidate.is_symlink():
                return candidate
        return None

    def has(self, resource_id: str) -> bool:
        return self.find(resource_id) is not None

    def delete(self, resource_id: str) -> bool:
        """Remove Sam's copy. True when no copy remains afterwards."""

        found = self.find(resource_id)
        if found is None:
            return True
        found.unlink(missing_ok=True)
        self._sync_dir()
        return not found.exists()

    def sweep(self, known_resource_ids: Iterable[str]) -> int:
        """Delete files that belong to no stored document (orphans)."""

        known = set(known_resource_ids)
        removed = 0
        for entry in self._root.iterdir():
            stem = entry.name.split(".", 1)[0]
            orphan = entry.name.startswith(_TMP_PREFIX) or stem not in known
            if orphan and (entry.is_file() or entry.is_symlink()):
                entry.unlink(missing_ok=True)
                removed += 1
        if removed:
            self._sync_dir()
        return removed

    def file_names(self) -> list[str]:
        return sorted(entry.name for entry in self._root.iterdir())

    def _sync_dir(self) -> None:
        try:
            fd = os.open(self._root, os.O_RDONLY)
        except OSError:
            return
        try:
            os.fsync(fd)
        except OSError:
            pass
        finally:
            os.close(fd)


__all__ = ["SamOriginalFiles"]
