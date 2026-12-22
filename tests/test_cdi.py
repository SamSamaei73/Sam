"""CDI — Control & Decision Interface.

The pipeline: intent → capability registry → PermissionEngine → bounded
executor → verified structured result → one grouped history entry. Nothing
touches the real Mac here: input, Spotify and the vision locator are fakes
that record what CDI asked of them.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from sam.agent.models import AgentRequest
from sam.apps.agent import AppCommandAgent, activity_entry
from sam.apps.catalog import AppCatalog
from sam.apps.commands import AppCommandRouter
from sam.cdi import registry as caps
from sam.cdi.mac import Capture, FrontApp, WindowInfo
from sam.cdi.router import (
    ActionStatus,
    CdiRouter,
    parse_intent,
    parse_shortcut,
)
from sam.cdi.spotify import SCRIPTS, SpotifyDesktop
from sam.cdi.vision import Point, to_screen
from sam.permissions.models import PermissionResource
from tests.test_app_control import NOW, make_app, rig  # noqa: F401

WINDOW = WindowInfo(77, 500, 100, 100, 800, 600)


@dataclass
class FakeInput:
    front: str = "com.apple.TextEdit"
    accessibility: bool = True
    screen: bool = True
    calls: list[tuple[Any, ...]] = field(default_factory=list)

    def accessibility_granted(self) -> bool:
        return self.accessibility

    def screen_capture_granted(self) -> bool:
        return self.screen

    def target_app(self, exclude: frozenset[str]) -> FrontApp | None:
        return None if self.front in exclude else FrontApp(self.front, 500)

    def front_window(self, pid: int) -> WindowInfo | None:
        return WINDOW

    def capture_window(self, window: WindowInfo) -> Capture:
        return Capture(b"png", window, 1600, 1200)

    def activate(self, bundle_id: str) -> None:
        self.calls.append(("activate", bundle_id))

    def scroll(self, lines: int) -> None:
        self.calls.append(("scroll", lines))

    def type_text(self, text: str) -> None:
        self.calls.append(("type", text))

    def shortcut(self, modifiers: tuple[str, ...], key: str) -> None:
        self.calls.append(("shortcut", modifiers, key))

    def click(
        self, x: float, y: float, *, button: str = "left", count: int = 1
    ) -> None:
        self.calls.append(("click", x, y, button, count))

    window: Any = None
    refuse_window: bool = False

    def window_frame(self, pid: int) -> Any:
        from sam.cdi.windows import Frame

        if self.window is None:
            self.window = Frame(100, 100, 800, 600)
        return self.window

    def screen_frame(self, near: Any = None) -> Any:
        from sam.cdi.windows import Frame

        return Frame(0, 0, 1512, 982)

    def set_window(self, pid: int, frame: Any) -> Any:
        self.calls.append(("window", frame))
        if self.refuse_window:
            return self.window
        self.window = frame
        return frame


TRACKS = [
    ("So What", "Miles Davis", "spotify:track:1"),
    ("Freddie Freeloader", "Miles Davis", "spotify:track:2"),
    ("Blue in Green", "Miles Davis", "spotify:track:3"),
]


class FakeSpotify:
    """A stateful player: commands really change what ``now_playing``
    reports, so CDI's verification has something real to check. ``frozen``
    simulates an app that accepts commands but never changes state."""

    def __init__(self, error: str = "", *, frozen: bool = False) -> None:
        self.scripts: list[str] = []
        self.error = error
        self.frozen = frozen
        self.state = "playing"
        self.index = 0
        self.position = 42

    def commands(self) -> list[str]:
        return [s for s in self.scripts if s != SCRIPTS["now_playing"]]

    def __call__(self, script: str) -> tuple[int, str, str]:
        self.scripts.append(script)
        if self.error:
            return (1, "", self.error)
        if script == SCRIPTS["now_playing"]:
            name, artist, track_id = TRACKS[self.index]
            return (0, f"{self.state}\t{name}\t{artist}\t{track_id}\t{self.position}\n", "")
        if self.frozen:
            return (0, "", "")
        if script == SCRIPTS["play"]:
            self.state = "playing"
        elif script == SCRIPTS["pause"]:
            self.state = "paused"
        elif script == SCRIPTS["next"]:
            self.index = (self.index + 1) % len(TRACKS)
            self.position = 0
        elif script == SCRIPTS["previous"]:
            self.index = (self.index - 1) % len(TRACKS)
            self.position = 0
        return (0, "", "")


@pytest.fixture
def cdi(rig: dict[str, Any], tmp_path: Path) -> dict[str, Any]:  # noqa: F811
    apps = tmp_path / "Applications"
    make_app(apps, "Spotify", "com.spotify.client")
    make_app(apps, "TextEdit", "com.apple.TextEdit")
    make_app(apps, "Sam", "app.sam.desktop")
    control = rig["control"]
    control.catalog = AppCatalog(roots=(apps,))
    settings: dict[str, str] = {"apps.control": "on", "apps.power_user": "on"}
    runner = FakeSpotify()
    fake = FakeInput()
    located: list[str] = []

    def locator(capture: Capture, target: str) -> Point | None:
        located.append(target)
        return to_screen(capture, 500, 500) if "search" in target else None

    router = CdiRouter(
        AppCommandRouter(control),
        spotify=SpotifyDesktop(runner),
        input_backend=fake,
        locator=locator,
        settings=settings.get,
    )
    control.listeners.append(router.sync_grants)
    for bundle in ("com.spotify.client", "com.apple.TextEdit", "com.apple.Safari"):
        control.set_access(bundle, "allowed")
    return {**rig, "router": router, "input": fake, "spotify": runner,
            "settings": settings, "located": located}  # fmt: skip


def approve(cdi: dict[str, Any], cid: str) -> None:
    cdi["confirmations"].decide(cid, approved=True, now=NOW)


# ---------------------------------------------------------------- parsing


@pytest.mark.parametrize(
    ("text", "capability", "verb", "arg"),
    [
        ("Play music.", caps.MEDIA_PLAYBACK, "play", None),
        ("Sam, pause Spotify", caps.MEDIA_PLAYBACK, "pause", None),
        ("Pause", caps.MEDIA_PLAYBACK, "pause", None),
        ("Next song", caps.MEDIA_PLAYBACK, "next", None),
        ("play the previous track", caps.MEDIA_PLAYBACK, "previous", None),
        ("What's playing?", caps.MEDIA_PLAYBACK, "now_playing", None),
        (
            "Play Kind of Blue on Spotify",
            caps.MEDIA_SPECIFIC,
            "play_specific",
            "Kind of Blue",
        ),
        ("Scroll down.", caps.SCROLL, "scroll", "down"),
        ("Type hello.", caps.KEYBOARD_TYPE, "type", "hello"),
        ("Click the search field.", caps.MOUSE_CLICK, "click", "the search field"),
        ("press cmd+s", caps.KEYBOARD_SHORTCUT, "shortcut", "cmd+s"),
        ("Move this window to the left", caps.WINDOW_MOVE, "window", "left"),
        ("Center this window", caps.WINDOW_MOVE, "window", "center"),
        ("resize the window to 1200x800", caps.WINDOW_MOVE, "window", "size:1200x800"),
        ("Make the window smaller", caps.WINDOW_MOVE, "window", "smaller"),
        ("Zoom in", caps.VIEW_ZOOM, "zoom", "in"),
        ("پنجره رو وسط بذار", caps.WINDOW_MOVE, "window", "center"),
        ("Create a simple blue robot image.", caps.IMAGE_GENERATE, "generate", "simple blue robot"),
        ("Create an image of a lighthouse at dusk", caps.IMAGE_GENERATE, "generate", "a lighthouse at dusk"),
        ("Open it in Preview.", caps.IMAGE_OPEN, "open_preview", None),
        ("آهنگ رو قطع کن", caps.MEDIA_PLAYBACK, "pause", None),
        ("آهنگ بعدی", caps.MEDIA_PLAYBACK, "next", None),
        ("سام، موزیک پخش کن", caps.MEDIA_PLAYBACK, "play", None),
        ("برو پایین", caps.SCROLL, "scroll", "پایین"),
        ("بنویس سلام", caps.KEYBOARD_TYPE, "type", "سلام"),
    ],
)
def test_intents(text: str, capability: str, verb: str, arg: str | None) -> None:
    intent = parse_intent(text)
    assert intent is not None
    assert (intent.capability, intent.verb, intent.argument) == (capability, verb, arg)


@pytest.mark.parametrize(
    "text",
    [
        "Stop",
        "What's the weather?",
        "Play a game with me",
        "Tell me about typing speed",
        "Open Finder",
    ],
)
def test_non_actions_are_not_intercepted(text: str) -> None:
    assert parse_intent(text) is None


def test_dangerous_shortcuts_are_out_of_scope() -> None:
    assert parse_shortcut("cmd+s") == (("cmd",), "s")
    assert parse_shortcut("cmd+q") is None
    assert parse_shortcut("cmd+w") is None
    assert parse_shortcut("cmd+delete") is None
    assert parse_shortcut("hyper+x") is None


# ---------------------------------------------------------------- Spotify


def test_spotify_playback_runs_fixed_scripts_after_permission(
    cdi: dict[str, Any],
) -> None:
    router = cdi["router"]
    for said, script, reply in [
        ("Pause Spotify", "pause", "Paused."),
        ("Play music", "play", "Playing."),
        ("Next track", "next", "Next track."),
        ("Previous song", "previous", "Previous track."),
    ]:
        outcome = router.handle(said)
        assert outcome is not None and outcome.result.status == "ok", said
        assert outcome.message == reply
        assert cdi["spotify"].commands()[-1] == SCRIPTS[script]
    now = router.handle("What's playing?")
    assert now is not None and now.message == "Now playing: So What by Miles Davis."
    assert all(s in SCRIPTS.values() for s in cdi["spotify"].scripts)
    assert activity_entry(now.result)[0] == "Spotify: Checked what's playing"


def test_spotify_not_allowed_is_a_precise_reason_not_a_generic_refusal(
    cdi: dict[str, Any],
) -> None:
    cdi["control"].set_access("com.spotify.client", None)
    outcome = cdi["router"].handle("Pause the music")
    assert outcome is not None and outcome.result.status == "denied"
    assert outcome.message == "Spotify isn't allowed. Enable it in Permissions."
    assert cdi["spotify"].scripts == []
    opened = cdi["router"].handle("Open Spotify")
    assert opened is not None and "can't" not in opened.message.lower()
    assert "Enable it in Permissions" in opened.message


def test_specific_song_needs_accessibility_and_says_so(
    cdi: dict[str, Any],
) -> None:
    cdi["input"].accessibility = False
    outcome = cdi["router"].handle("Play Kind of Blue on Spotify")
    assert outcome is not None and outcome.result.status == "not_found"
    assert "Accessibility" in outcome.message
    assert cdi["spotify"].commands() == []


def test_spotify_automation_permission_gives_guidance(cdi: dict[str, Any]) -> None:
    cdi["router"].spotify = SpotifyDesktop(FakeSpotify(error="execution error (-1743)"))
    outcome = cdi["router"].handle("pause")
    assert outcome is not None and "Automation" in outcome.message


def test_confirm_each_time_playback_needs_a_fresh_approval(cdi: dict[str, Any]) -> None:
    router = cdi["router"]
    cdi["control"].set_access("com.spotify.client", "confirm")
    first = router.handle("Pause", execution_id="turn-1")
    assert first is not None and first.result.status == "confirmation_required"
    assert cdi["spotify"].scripts == []
    cid = router.take_confirmation("turn-1")
    assert cid == first.result.confirmation_id
    approve(cdi, cid)
    done = router.confirm(cid)
    assert done is not None and done.status == "ok"
    assert cdi["spotify"].commands() == [SCRIPTS["pause"]]
    assert router.confirm(cid) is None or router.confirm(cid).status != "ok"  # type: ignore[union-attr]
    assert len(cdi["spotify"].commands()) == 1


# ------------------------------------------------------- mouse / keyboard


def test_in_app_control_is_off_until_the_owner_turns_it_on(cdi: dict[str, Any]) -> None:
    cdi["settings"]["apps.control"] = "off"
    cdi["router"].sync_grants()
    outcome = cdi["router"].handle("Scroll down")
    assert outcome is not None and outcome.result.status == "denied"
    assert "In-app control is off" in outcome.message
    assert cdi["input"].calls == []
    grants = cdi["grants"].list_grants(principal=cdi["control"].principal)
    assert not [
        g
        for g in grants
        if g.resource is PermissionResource.COMPUTER and g.revoked_at is None
    ]


def test_power_user_scroll_runs_in_the_allowed_front_app(cdi: dict[str, Any]) -> None:
    outcome = cdi["router"].handle("Scroll down")
    assert outcome is not None and outcome.result.status == "ok"
    assert outcome.message == "Scrolled."
    assert cdi["input"].calls == [("activate", "com.apple.TextEdit"), ("scroll", -5)]
    assert activity_entry(outcome.result) == ("TextEdit: Scrolled", "completed")


def test_without_power_user_mouse_steps_are_confirmed(cdi: dict[str, Any]) -> None:
    cdi["settings"]["apps.power_user"] = "off"
    cdi["router"].sync_grants()
    outcome = cdi["router"].handle("Scroll up", execution_id="t")
    assert outcome is not None and outcome.result.status == "confirmation_required"
    assert cdi["input"].calls == []


def test_typing_is_high_risk_confirmed_once_and_never_replayable(
    cdi: dict[str, Any],
) -> None:
    router = cdi["router"]
    outcome = router.handle("Type hello.", execution_id="turn-9")
    assert outcome is not None and outcome.result.status == "confirmation_required"
    assert cdi["input"].calls == []  # nothing runs before approval
    cid = router.take_confirmation("turn-9")
    assert cid
    approve(cdi, cid)
    done = router.confirm(cid)
    assert done is not None and done.status == "ok"
    assert ("type", "hello") in cdi["input"].calls
    typed = len(cdi["input"].calls)
    again = router.confirm(cid)
    assert again is None or again.status != "ok"
    assert len(cdi["input"].calls) == typed
    # An approval for one text can't type another.
    other = router.handle("Type goodbye", execution_id="turn-10")
    assert other is not None and other.result.confirmation_id != cid


def test_actions_outside_an_allowed_app_fail_closed(cdi: dict[str, Any]) -> None:
    cdi["input"].front = "com.apple.mail"  # installed, never allowed
    for said in ("Scroll down", "Type hi", "Click the search field", "press cmd+s"):
        outcome = cdi["router"].handle(said)
        assert outcome is not None and outcome.result.status == "denied", said
    cdi["input"].front = "com.example.unknown"
    outcome = cdi["router"].handle("Scroll down")
    assert outcome is not None and outcome.result.status == "denied"
    assert cdi["input"].calls == []
    assert cdi["located"] == []  # never even looked at the screen


def test_sam_itself_is_never_the_target(cdi: dict[str, Any]) -> None:
    cdi["input"].front = "app.sam.desktop"
    outcome = cdi["router"].handle("Scroll down")
    assert outcome is not None and outcome.result.status == "not_found"
    assert cdi["input"].calls == []


def test_missing_accessibility_gives_os_guidance(cdi: dict[str, Any]) -> None:
    cdi["input"].accessibility = False
    outcome = cdi["router"].handle("Scroll down")
    assert outcome is not None and "Accessibility" in outcome.message
    assert cdi["input"].calls == []


def test_click_uses_on_device_vision_and_stays_inside_the_window(
    cdi: dict[str, Any],
) -> None:
    outcome = cdi["router"].handle("Click the search field")
    assert outcome is not None and outcome.result.status == "ok"
    assert cdi["located"] == ["the search field"]
    clicks = [c for c in cdi["input"].calls if c[0] == "click"]
    assert clicks == [("click", 500.0, 400.0, "left", 1)]
    missing = cdi["router"].handle("Click the purple unicorn")
    assert missing is not None and "couldn't find that on the screen" in missing.message


def test_vision_points_outside_the_window_are_refused() -> None:
    capture = Capture(b"", WINDOW, 1600, 1200)
    assert to_screen(capture, 1001, 10) is None
    assert to_screen(capture, -1, 10) is None
    point = to_screen(capture, 0, 0)
    assert point is not None and WINDOW.contains(point.x, point.y)


def test_typed_text_is_bounded(cdi: dict[str, Any]) -> None:
    long = cdi["router"].handle("Type " + "x" * 600)
    assert long is not None and long.result.status == "denied"
    control = cdi["router"].handle("Type a\x07b")
    assert control is not None and control.result.status == "denied"


def test_unrecognised_window_phrases_get_the_supported_list(cdi: dict[str, Any]) -> None:
    outcome = cdi["router"].handle("Move this window diagonally")
    assert outcome is not None and outcome.result.status == "not_found"
    assert outcome.message.startswith("I can center the window")
    assert not [c for c in cdi["input"].calls if c[0] == "window"]


# ------------------------------------------------------- navigation


def test_search_and_destinations_open_in_the_allowed_browser(
    cdi: dict[str, Any],
) -> None:
    router = cdi["router"]
    outcome = router.handle("Open Safari and search for local llm benchmarks")
    assert outcome is not None and outcome.result.status == "ok"
    assert (
        cdi["recorder"].calls[-1][-1]
        == "https://duckduckgo.com/?q=local+llm+benchmarks"
    )
    prs = router.handle("Take me to my GitHub pull requests")
    assert prs is not None and prs.result.status == "ok"
    assert cdi["recorder"].calls[-1][-1] == "https://github.com/pulls"
    assert router.handle("search my knowledge for invoices") is None or (
        "duckduckgo" not in str(cdi["recorder"].calls[-1])
    )


def test_compound_open_commands_route_to_the_app_router(cdi: dict[str, Any]) -> None:
    cdi["control"].set_access("com.apple.finder", "allowed")
    outcome = cdi["router"].handle("Open Finder and go to Sam project")
    assert outcome is not None and outcome.result.status == "ok"
    assert cdi["recorder"].calls[-1][-1] == str(Path.home() / "Documents")


# ------------------------------------------------------- manifest


def test_manifest_lists_only_real_capabilities_and_no_secrets(
    cdi: dict[str, Any],
) -> None:
    text = cdi["router"].manifest()
    assert "Spotify (allowed)" in text
    assert "spotify.playback" in text.split("Available now:")[1].split("\n")[0]
    assert "spotify.play_specific" in text.split("Available now:")[1].split("\n")[0]
    assert "window.move" in text.split("Available now:")[1].split("\n")[0]
    assert "local_image.generate (not_supported)" in text
    assert "Never claim Sam cannot use the computer" in text
    assert "/" not in text.split("Approved places:")[1].split("\n")[0]
    cdi["input"].accessibility = False
    assert "keyboard.type (os_permission: needs macOS Accessibility for Sam)" in cdi["router"].manifest()
    assert "spotify.play_specific (os_permission: needs macOS Accessibility for Sam)" in cdi["router"].manifest()


def test_agent_injects_the_live_manifest(cdi: dict[str, Any]) -> None:
    seen: list[Any] = []

    class ContextAgent:
        def execute(
            self,
            request,
            execution_id="direct",
            *,
            response_language=None,
            context=None,
            history=None,
        ):  # type: ignore[no-untyped-def]
            from sam.agent.models import AgentResponse

            seen.append(context)
            return AgentResponse(message="ok", execution_id=execution_id)

    router = cdi["router"]
    agent = AppCommandAgent(ContextAgent(), router, note=router.manifest)
    agent.execute(AgentRequest(message="What can you do on my Mac?"))
    assert "[Sam CDI trusted capability manifest]" in seen[0][-1]
    result = agent.execute(AgentRequest(message="Pause"), "turn-x")
    assert result.message == "Paused."
    assert router.handled("turn-x")


def test_results_carry_only_safe_metadata() -> None:
    from sam.cdi.router import CdiResult

    result = CdiResult(
        "spotify.pause", ActionStatus.SUCCESS, "Spotify", detail={"track": "x"}
    )
    assert result.metadata() == {"action": "spotify.pause", "status": "success"}


def test_durable_owner_settings_accept_every_choice_key() -> None:
    """Every key in CHOICES must fit the SQLite closed-key schema."""

    from sam.storage.database import Database
    from sam.storage.migrations import migrate
    from sam.storage.settings import CHOICES, SQLiteOwnerSettings

    db = Database(":memory:")
    migrate(db)
    settings = SQLiteOwnerSettings(db)
    for key, values in CHOICES.items():
        settings.set_choice(key, values[0])
        assert settings.choice(key) == values[0]
    settings.set_choice("apps.control", "on")
    assert settings.choice("apps.control") == "on"
