"""Launch an owner-allowed app, optionally with a file, folder or URL.

One fixed program (``/usr/bin/open``) with fixed flags and validated
arguments: no shell, no free-form command, nothing from a prompt reaches an
argument without validation. Paths must be existing places the owner allowed;
URLs must be http(s).
"""

from __future__ import annotations

import re
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from sam.apps.catalog import BUNDLE_ID

OPEN = "/usr/bin/open"


# Spotify's own documented search deep link, for the Spotify app ONLY. The
# query is percent-encoded by trusted code (no spaces, quotes or schemes).
SPOTIFY_BUNDLE = "com.spotify.client"
SPOTIFY_SEARCH = re.compile(r"spotify:search:[A-Za-z0-9%._~\-]{1,600}")


def valid_url(url: str) -> bool:
    if not isinstance(url, str) or len(url) > 2048 or any(c in url for c in "\r\n\t "):
        return False
    parts = urlsplit(url)
    return parts.scheme in ("http", "https") and bool(parts.hostname)


class MacLauncher:
    def __init__(self, run: Callable[..., Any] = subprocess.run) -> None:
        self._run = run

    def open(self, bundle_id: str, target: str | None = None) -> bool:
        if not BUNDLE_ID.fullmatch(bundle_id):
            return False
        args = [OPEN, "-b", bundle_id]
        if target is not None:
            if bundle_id == SPOTIFY_BUNDLE and SPOTIFY_SEARCH.fullmatch(target):
                args.append(target)
            elif valid_url(target):
                args.append(target)
            else:
                path = Path(target)
                if not path.is_absolute() or not path.exists():
                    return False
                args.append(str(path.resolve()))
        try:
            result = self._run(args, capture_output=True, timeout=20, check=False)
        except Exception:
            return False
        return getattr(result, "returncode", 1) == 0


__all__ = ["SPOTIFY_SEARCH", "MacLauncher", "valid_url"]
