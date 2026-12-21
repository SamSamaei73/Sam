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
import time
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
        "set s to \"paused\"\n"
        "if player state is playing then set s to \"playing\"\n"
        "if player state is stopped then return \"stopped\"\n"
        "return s & tab & (name of current track) & tab & (artist of current track)"
        " & tab & (id of current track) & tab & (player position as integer)\n"
        "end tell"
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
    track_id: str | None = None
    position: int | None = None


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
        if len(parts) < 3 or parts[0] not in ("playing", "paused"):
            return PlaybackResult(True, state="stopped")
        position = int(parts[4]) if len(parts) > 4 and parts[4].isdigit() else None
        return PlaybackResult(
            True,
            state=parts[0],
            track=parts[1][:120],
            artist=parts[2][:120],
            track_id=parts[3][:120] if len(parts) > 3 else None,
            position=position,
        )

    def verified(
        self, command: Command, sleep: object = None, attempts: int = 6
    ) -> PlaybackResult:
        """Run ``command`` and confirm the PLAYER STATE changed, instead of
        trusting the script's exit code: play → playing, pause → paused,
        next/previous → another track (or the same one restarted)."""

        if command == "now_playing":
            return self.run(command)
        pause = sleep or time.sleep
        before = self.run("now_playing")
        if not before.ok:
            return before
        done = self.run(command)
        if not done.ok:
            return done
        after = before
        for _ in range(attempts):
            pause(0.25)  # type: ignore[operator]
            after = self.run("now_playing")
            if not after.ok:
                return after
            if _changed(command, before, after):
                return after
        return PlaybackResult(False, "not_verified", after.state, after.track, after.artist)

def _changed(command: str, before: PlaybackResult, after: PlaybackResult) -> bool:
    if command == "play":
        return after.state == "playing"
    if command == "pause":
        return after.state in ("paused", "stopped")
    if after.track_id and after.track_id != before.track_id:
        return True
    # "previous" early in a track restarts it: the position jumps back.
    return (
        command == "previous"
        and after.position is not None
        and after.position <= 3
        and (before.position or 0) > after.position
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
