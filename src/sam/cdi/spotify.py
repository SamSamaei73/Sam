"""Spotify playback for CDI.

Structured integration first: the Spotify Web API (OAuth) is the only way
to play a SPECIFIC song/artist/album/playlist. It is not configured on this
Mac, so ``web_api_configured`` is False and CDI says so precisely ("Playing
a specific song needs the Spotify connection…") instead of pretending.

Desktop fallback (owner-approved, reliable): the Spotify app's own Apple
Events dictionary, through FIXED scripts only — no model or user text is
ever placed in a script. macOS asks the owner once ("Sam wants to control
Spotify") — Automation permission; until it's granted the call fails and
CDI reports NOT_AVAILABLE with guidance.
"""

from __future__ import annotations

import subprocess  # nosec B404 - fixed binary, fixed scripts, no shell
from dataclasses import dataclass
from typing import Literal

SPOTIFY = "com.spotify.client"
OSASCRIPT = "/usr/bin/osascript"

Command = Literal["play", "pause", "next", "previous", "now_playing"]

_TELL = f'tell application id "{SPOTIFY}"'
SCRIPTS: dict[str, str] = {
    "play": f"{_TELL} to play",
    "pause": f"{_TELL} to pause",
    "next": f"{_TELL} to next track",
    "previous": f"{_TELL} to previous track",
    "now_playing": (
        f"{_TELL}\n"
        "if player state is playing then\n"
        'return "playing" & tab & (name of current track) & tab & (artist of current track)\n'
        "else\n"
        'return "paused" & tab & (name of current track) & tab & (artist of current track)\n'
        "end if\nend tell"
    ),
}

# errAEEventNotPermitted: the owner hasn't allowed Automation (yet).
NOT_PERMITTED = "-1743"


@dataclass(frozen=True)
class PlaybackResult:
    ok: bool
    reason: str | None = None  # "automation_required" | "not_running" | "failed"
    state: str | None = None
    track: str | None = None
    artist: str | None = None


class SpotifyDesktop:
    web_api_configured = False

    def __init__(self, runner: object | None = None) -> None:
        self._run = runner or _osascript

    def run(self, command: Command) -> PlaybackResult:
        script = SCRIPTS[command]
        code, out, err = self._run(script)  # type: ignore[operator]
        if code != 0:
            if NOT_PERMITTED in err:
                return PlaybackResult(False, "automation_required")
            return PlaybackResult(False, "failed")
        if command != "now_playing":
            return PlaybackResult(True)
        parts = out.strip().split("\t")
        if len(parts) != 3 or parts[0] not in ("playing", "paused"):
            return PlaybackResult(True, state="stopped")
        return PlaybackResult(
            True, state=parts[0], track=parts[1][:120], artist=parts[2][:120]
        )


def _osascript(script: str) -> tuple[int, str, str]:
    if script not in SCRIPTS.values():  # defence in depth: fixed scripts only
        return (1, "", "refused")
    try:
        done = subprocess.run(  # nosec B603
            [OSASCRIPT, "-e", script],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except subprocess.TimeoutExpired:
        # A pending "Sam wants to control Spotify" prompt blocks the call.
        return (1, "", NOT_PERMITTED)
    except (OSError, subprocess.SubprocessError):
        return (1, "", "failed")
    return (done.returncode, done.stdout, done.stderr)


__all__ = ["SCRIPTS", "SPOTIFY", "PlaybackResult", "SpotifyDesktop"]
