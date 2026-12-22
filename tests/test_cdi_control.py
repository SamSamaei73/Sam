"""CDI live-control slice: windows, zoom, verified Spotify, Persian
commands (by codepoint), the offline path and the permissions UI states."""

from __future__ import annotations

import unicodedata
from typing import Any

import pytest

from sam.apps import os_permissions
from sam.cdi import registry as caps
from sam.cdi.router import ActionStatus, CdiRouter, parse_intent
from sam.cdi.spotify import SCRIPTS, SpotifyDesktop
from sam.cdi.windows import (
    MENU_BAR,
    MIN_HEIGHT,
    MIN_WIDTH,
    Frame,
    close_enough,
    plan_frame,
)
from tests.test_app_control import rig  # noqa: F401
from tests.test_cdi import FakeSpotify, approve, cdi  # noqa: F401

SCREEN = Frame(0, 0, 1512, 982)
WIN = Frame(100, 100, 800, 600)


# ----------------------------------------------------------- window plans


@pytest.mark.parametrize(
    ("op", "expected"),
    [
        ("center", Frame(356, 206, 800, 600)),
        ("left", Frame(0, 100, 800, 600)),
        ("right", Frame(712, 100, 800, 600)),
        ("up", Frame(100, MENU_BAR, 800, 600)),
        ("left_half", Frame(0, MENU_BAR, 756, 952)),
        ("right_half", Frame(756, MENU_BAR, 756, 952)),
        ("fill", Frame(0, MENU_BAR, 1512, 952)),
    ],
)
def test_window_plans(op: str, expected: Frame) -> None:
    assert plan_frame(op, WIN, SCREEN) == expected


def test_window_plans_are_always_clamped_on_screen() -> None:
    huge = plan_frame("size", WIN, SCREEN, (9999, 9999))
    assert huge == Frame(0, MENU_BAR, 1512, 952)
    tiny = plan_frame("size", WIN, SCREEN, (10, 10))
    assert tiny is not None and (tiny.width, tiny.height) == (MIN_WIDTH, MIN_HEIGHT)
    off = plan_frame("bigger", Frame(5000, 5000, 800, 600), SCREEN)
    assert off is not None and off.x + off.width <= 1512 and off.y + off.height <= 982
    assert plan_frame("rotate", WIN, SCREEN) is None
    assert plan_frame("size", WIN, SCREEN, None) is None
    # A second display to the right is respected (its own origin).
    right = plan_frame("center", WIN, Frame(1512, 0, 3440, 1440))
    assert right is not None and right.x >= 1512


# ------------------------------------------------------------ window CDI


def test_power_user_centers_the_allowed_window_and_verifies_it(cdi: dict[str, Any]) -> None:  # noqa: F811
    outcome = cdi["router"].handle("Center this window")
    assert outcome is not None and outcome.result.status == "ok", outcome.message
    assert outcome.message == "Done."
    moved = [c for c in cdi["input"].calls if c[0] == "window"]
    assert moved and close_enough(moved[-1][1], Frame(356, 206, 800, 600))
    assert outcome.result.action == "Arranged the window"


def test_a_window_that_will_not_move_is_reported_not_assumed(cdi: dict[str, Any]) -> None:  # noqa: F811
    cdi["input"].refuse_window = True
    outcome = cdi["router"].handle("Move this window to the left half")
    assert outcome is not None and outcome.result.status == "failed"
    assert "kept its window" in outcome.message


def test_window_steps_ask_first_without_power_user(cdi: dict[str, Any]) -> None:  # noqa: F811
    cdi["settings"]["apps.power_user"] = "off"
    cdi["router"].sync_grants()
    first = cdi["router"].handle("Make the window bigger", execution_id="w1")
    assert first is not None and first.result.status == "confirmation_required"
    assert not [c for c in cdi["input"].calls if c[0] == "window"]
    cid = cdi["router"].take_confirmation("w1")
    approve(cdi, cid)
    done = cdi["router"].confirm(cid)
    assert done is not None and done.status == "ok"
    replay = cdi["router"].confirm(cid)
    assert replay is None or replay.status != "ok"
    assert len([c for c in cdi["input"].calls if c[0] == "window"]) == 1


def test_window_control_never_targets_sam_or_unallowed_apps(cdi: dict[str, Any]) -> None:  # noqa: F811
    cdi["input"].front = "app.sam.desktop"
    sam = cdi["router"].handle("Center this window")
    assert sam is not None and sam.result.status != "ok"
    cdi["input"].front = "com.apple.Terminal"
    other = cdi["router"].handle("Center this window")
    assert other is not None and other.result.status == "denied"
    assert not [c for c in cdi["input"].calls if c[0] == "window"]


def test_window_control_is_off_with_in_app_control(cdi: dict[str, Any]) -> None:  # noqa: F811
    cdi["settings"]["apps.control"] = "off"
    outcome = cdi["router"].handle("Center this window")
    assert outcome is not None and "In-app control is off" in outcome.message


def test_zoom_is_a_fixed_shortcut_in_the_allowed_app(cdi: dict[str, Any]) -> None:  # noqa: F811
    outcome = cdi["router"].handle("Zoom in")
    assert outcome is not None and outcome.result.status == "ok"
    assert ("shortcut", ("cmd",), "=") in cdi["input"].calls
    cdi["router"].handle("Zoom out")
    assert ("shortcut", ("cmd",), "-") in cdi["input"].calls


# ------------------------------------------------------- verified Spotify


def test_spotify_success_means_the_player_state_changed(cdi: dict[str, Any]) -> None:  # noqa: F811
    router, player = cdi["router"], cdi["spotify"]
    assert router.handle("Pause").message == "Paused."  # type: ignore[union-attr]
    assert player.state == "paused"
    assert router.handle("Play").message == "Playing."  # type: ignore[union-attr]
    assert player.state == "playing"
    assert router.handle("Next song").message == "Next track."  # type: ignore[union-attr]
    assert player.index == 1
    assert router.handle("Previous song").message == "Previous track."  # type: ignore[union-attr]
    assert player.index == 0
    now = router.handle("What's playing?")
    assert now is not None and now.message == "Now playing: So What by Miles Davis."


def test_exit_code_zero_without_a_state_change_is_not_success(cdi: dict[str, Any]) -> None:  # noqa: F811
    frozen = FakeSpotify(frozen=True)
    cdi["router"].spotify = SpotifyDesktop(frozen)
    spotify = cdi["router"].spotify
    spotify.verified = lambda verb, sleep=None, attempts=6: SpotifyDesktop.verified(  # type: ignore[method-assign]
        spotify, verb, sleep=lambda _s: None, attempts=attempts
    )
    outcome = cdi["router"].handle("Pause")
    assert outcome is not None and outcome.result.status == "failed"
    assert "didn't start playing" in outcome.message


def test_previous_early_in_a_track_restarts_it() -> None:
    player = FakeSpotify()
    player.position = 30

    def run(script: str) -> tuple[int, str, str]:
        if script == SCRIPTS["previous"]:
            player.scripts.append(script)
            player.position = 0  # same track, restarted
            return (0, "", "")
        return player(script)

    result = SpotifyDesktop(run).verified("previous", sleep=lambda _s: None)
    assert result.ok and result.position == 0


# -------------------------------------------------------- Persian, by codepoint


PERSIAN = {
    # Built from explicit codepoints: immune to terminal/editor RTL display.
    "open_spotify": "\u0627\u0633\u067e\u0627\u062a\u06cc\u0641\u0627\u06cc \u0631\u0648 \u0628\u0627\u0632 \u06a9\u0646",
    "play": "\u0645\u0648\u0632\u06cc\u06a9 \u0631\u0648 \u067e\u062e\u0634 \u06a9\u0646",
    "pause": "\u0645\u0648\u0632\u06cc\u06a9 \u0631\u0648 \u0645\u062a\u0648\u0642\u0641 \u06a9\u0646",
    "next": "\u0622\u0647\u0646\u06af \u0628\u0639\u062f\u06cc",
}


def test_persian_strings_are_stored_in_logical_order() -> None:
    assert PERSIAN["play"] == "موزیک رو پخش کن"
    assert PERSIAN["next"] == "آهنگ بعدی"
    for text in PERSIAN.values():
        # Logical order: the first letter is the word's first letter, and no
        # presentation forms (U+FB50–U+FEFF) or bidi controls are present.
        assert not any("\ufb50" <= ch <= "\ufeff" for ch in text)
        assert not any(unicodedata.category(ch) == "Cf" for ch in text)
    assert PERSIAN["next"][0] == "\u0622"  # آ starts آهنگ


@pytest.mark.parametrize(
    ("key", "verb"), [("play", "play"), ("pause", "pause"), ("next", "next")]
)
def test_persian_playback_by_codepoint(key: str, verb: str, cdi: dict[str, Any]) -> None:  # noqa: F811
    intent = parse_intent(PERSIAN[key])
    assert intent is not None and (intent.capability, intent.verb) == (caps.MEDIA_PLAYBACK, verb)
    outcome = cdi["router"].handle(PERSIAN[key], "fa")
    assert outcome is not None and outcome.result.status == "ok"
    assert {"play": "پخش شد.", "pause": "متوقف شد.", "next": "آهنگ بعدی."}[key] == outcome.message


def test_persian_open_spotify_opens_spotify(cdi: dict[str, Any]) -> None:  # noqa: F811
    outcome = cdi["router"].handle(PERSIAN["open_spotify"], "fa")
    assert outcome is not None and outcome.result.status == "ok"
    assert "com.spotify.client" in cdi["recorder"].calls[-1]


# ------------------------------------------------- offline, deterministic


def test_playback_and_control_never_consult_a_model(rig: dict[str, Any], tmp_path: Any) -> None:  # noqa: F811
    from sam.apps.catalog import AppCatalog
    from sam.apps.commands import AppCommandRouter
    from tests.test_app_control import make_app

    def proposer(*_a: Any, **_k: Any) -> Any:
        raise AssertionError("a model was consulted")

    apps = tmp_path / "OfflineApps"
    make_app(apps, "Spotify", "com.spotify.client")
    control = rig["control"]
    control.catalog = AppCatalog(roots=(apps,))
    control.set_access("com.spotify.client", "allowed")
    router = CdiRouter(
        AppCommandRouter(control, proposer), spotify=SpotifyDesktop(FakeSpotify()),
        settings={"apps.control": "on"}.get,
    )  # fmt: skip
    for said in ("Pause.", "Play.", "Next.", "Open Spotify"):
        outcome = router.handle(said)
        assert outcome is not None and outcome.result.status == "ok", said


# --------------------------------------------- app-control language guard


def test_ambiguous_speech_never_launches_an_unrelated_app(cdi: dict[str, Any]) -> None:  # noqa: F811
    before = len(cdi["recorder"].calls)
    outcome = cdi["router"].handle("Open software.")
    assert outcome is not None and outcome.message == "Which app should I open?"
    assert len(cdi["recorder"].calls) == before
    fa = cdi["router"].handle("یه چیزی باز کن", "fa")
    assert fa is None or len(cdi["recorder"].calls) == before


def test_denied_app_gives_the_precise_reason(cdi: dict[str, Any]) -> None:  # noqa: F811
    cdi["control"].set_access("com.spotify.client", None)
    outcome = cdi["router"].handle("Open Spotify")
    assert outcome is not None and "Enable it in Permissions" in outcome.message
    assert "computer access" not in outcome.message.lower()


# ------------------------------------------------- OS permission states


def test_automation_state_maps_without_prompting(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[bool] = []

    class Lib:
        class _F:
            def __init__(self, fn: Any) -> None:
                self.fn = fn
                self.restype = self.argtypes = None

            def __call__(self, *a: Any) -> Any:
                return self.fn(*a)

        def __init__(self, code: int) -> None:
            self.AECreateDesc = self._F(lambda *a: 0)
            self.AEDisposeDesc = self._F(lambda *a: 0)

            def determine(desc: Any, cls: int, ev: int, ask: bool) -> int:
                asked.append(ask)
                return code

            self.AEDeterminePermissionToAutomateTarget = self._F(determine)

    for code, state in ((0, "granted"), (-1743, "denied"), (-1744, "not_determined"), (-600, "not_running")):
        monkeypatch.setattr(os_permissions, "_framework", lambda _n, c=code: Lib(c))
        assert os_permissions.automation_state("com.spotify.client") == state
    assert asked and not any(asked)  # never askUserIfNeeded
    assert os_permissions.automation_state("x" * 300) == "unknown"


def test_status_reports_per_app_automation(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(os_permissions, "automation_state", lambda b: "granted")
    status = os_permissions.status(("com.spotify.client",))
    assert status["automation:com.spotify.client"] == "granted"
    assert status["full_disk_access"] == "not_requested"


def test_results_status_enum_is_stable() -> None:
    assert {s.value for s in ActionStatus} == {
        "success", "failed", "denied", "confirm_required", "not_available",
    }  # fmt: skip


def test_open_settings_registers_this_build_before_opening_the_pane(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    registered: list[str] = []
    opened: list[list[str]] = []
    monkeypatch.setattr(os_permissions, "request_registration", registered.append)
    monkeypatch.setattr(os_permissions, "targeted_control_supported", lambda: False)

    class Done:
        returncode = 0

    monkeypatch.setattr(os_permissions.subprocess, "run", lambda argv, **kw: opened.append(argv) or Done())
    assert os_permissions.open_settings("accessibility")
    assert os_permissions.open_settings("screen_recording")
    assert os_permissions.open_settings("automation")
    assert registered == ["accessibility", "screen_recording"]
    assert [a[0] for a in opened] == ["/usr/bin/open"] * 3
    assert not os_permissions.open_settings("full_disk_access")
    # macOS 27.3+: a TARGETED request for Sam's workflow apps, not the old prompt.
    targeted: list[tuple[str, ...]] = []
    registered.clear()
    monkeypatch.setattr(os_permissions, "targeted_control_supported", lambda: True)
    monkeypatch.setattr(os_permissions, "request_control", lambda t, everything=False: targeted.append(t) or True)
    assert os_permissions.open_settings("accessibility")
    assert targeted == [os_permissions.WORKFLOW_APPS] and registered == []
