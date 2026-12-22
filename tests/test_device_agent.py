"""Full Device Agent Mode: Spotify search/play, multi-step tasks, structured
(Accessibility) clicks, verified typing, password-field protection and no
false success. Every Mac primitive is a fake that records what CDI asked."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import pytest

from sam.cdi import tasks
from sam.cdi.ax import UiElement, best_match, play_button, signature
from sam.cdi.mac import FrontApp
from sam.cdi.router import parse_intent
from tests.test_cdi import TRACKS, FakeInput, cdi, rig  # noqa: F401


@dataclass
class AgentInput(FakeInput):
    """FakeInput plus the structured-UI primitives of MacInput."""

    running_apps: set[str] = field(default_factory=lambda: {"com.spotify.client", "com.apple.TextEdit"})
    labels: list[str] = field(default_factory=lambda: ["Play Pink Floyd", "Search"])
    focused: str = ""
    secure: bool = False
    changes_on_click: bool = True
    player: Any = None
    ui_state: int = 0

    def running(self, bundle_id: str) -> FrontApp | None:
        return FrontApp(bundle_id, 600) if bundle_id in self.running_apps else None

    def ui_has(self, pid: int, query: str, *, play: bool = False) -> bool:
        return any(query.lower() in label.lower() for label in self.labels)

    def ui_press(self, pid: int, query: str, *, play: bool = False) -> str | None:
        self.calls.append(("press", query, play))
        if play:
            label = next((x for x in self.labels if x.lower().startswith("play ")), None)
            if label and self.player is not None:
                self.player.state, self.player.index = "playing", 2
            return label
        label = next((x for x in self.labels if query.lower() in x.lower()), None)
        if label and self.changes_on_click:
            self.ui_state += 1
        return label

    def ui_signature(self, pid: int) -> str:
        return f"ui-{self.ui_state}"

    def type_text(self, text: str) -> None:
        super().type_text(text)
        self.focused += text

    def focused_text(self, pid: int) -> str | None:
        return self.focused

    def focused_secure(self, pid: int) -> bool:
        return self.secure


@pytest.fixture
def agent(cdi: dict[str, Any]) -> dict[str, Any]:  # noqa: F811
    fake = AgentInput()
    fake.player = cdi["spotify"]
    router = cdi["router"]
    router.input = fake
    router._sleep = lambda _s: None
    opened: list[tuple[str, str | None]] = []

    class Launcher:
        def open(self, bundle_id: str, target: str | None = None) -> bool:
            opened.append((bundle_id, target))
            return True

    cdi["control"].launcher = Launcher()
    signals: list[tuple[str, ...]] = []
    router.signal = lambda *a: signals.append(a)
    return {**cdi, "input": fake, "opened": opened, "signals": signals}


# ----------------------------------------------------------- parsing


@pytest.mark.parametrize(
    ("text", "verb", "arg"),
    [
        ("Play Pink Floyd.", "play_specific", "Pink Floyd"),
        ("Play my Discover Weekly", "play_specific", "Discover Weekly"),
        ("Search for Interstellar soundtrack.", "search", "Interstellar soundtrack"),
        ("Search Spotify for Hans Zimmer", "search", "Hans Zimmer"),
        ("پینک فلوید رو پخش کن", "play_specific", "پینک فلوید"),
    ],
)
def test_music_requests_parse(text: str, verb: str, arg: str) -> None:
    intent = parse_intent(text)
    assert intent is not None and intent.verb == verb and intent.argument == arg


@pytest.mark.parametrize(
    ("text", "verb"),
    [
        ("Play your music in Spotify.", "play"),
        ("Play my music", "play"),
        ("So, play the next music.", "next"),
        ("Okay, play the previous song", "previous"),
        ("Um, pause the music.", "pause"),
    ],
)
def test_spoken_media_phrasings_parse(text: str, verb: str) -> None:
    # Live voice transcripts ("Play music" heard as "Play your music in Spotify").
    intent = parse_intent(text)
    assert intent is not None and intent.verb == verb


@pytest.mark.parametrize(
    "text",
    ["Play a game with me", "Search the web for the best song of 2020", "Play the piano for me"],
)
def test_non_music_is_not_spotify(text: str) -> None:
    intent = parse_intent(text)
    assert intent is None or intent.capability != "spotify.play_specific"


def test_plans_split_only_at_command_boundaries() -> None:
    apps = {"spotify": "com.spotify.client", "textedit": "com.apple.TextEdit"}

    def plan(text: str) -> list[tasks.Step] | None:
        return tasks.plan(text, resolve_app=lambda n: apps.get(n.lower().strip()), parse_intent=parse_intent)

    steps = plan("Open Spotify, search for Pink Floyd and play something")
    assert steps == [tasks.Step("open", "com.spotify.client"), tasks.Step("play_query", "Pink Floyd")]
    steps = plan("Open TextEdit, press cmd+n and type Hello from Sam")
    assert steps is not None and [s.kind for s in steps] == ["open", "intent", "intent"]
    assert steps[2].argument == "Hello from Sam"
    assert plan("Search for Simon and Garfunkel") is None  # one step, "and" inside
    assert plan("Open Spotify and tell me a joke") is None  # unknown piece: not a plan
    assert plan("Open Spotify and play music") == [
        tasks.Step("open", "com.spotify.client"),
        tasks.Step("intent", "", "play", "spotify.playback"),
    ]


# ------------------------------------------------------------ Spotify


def test_play_a_specific_song_searches_presses_and_verifies(agent: dict[str, Any]) -> None:
    out = agent["router"].handle("Play Pink Floyd")
    assert out is not None and out.result.status == "ok"
    assert out.message == f"Playing {TRACKS[2][0]} by {TRACKS[2][1]}."
    assert agent["opened"] == [("com.spotify.client", "spotify:search:Pink%20Floyd")]
    assert ("press", "Pink Floyd", True) in agent["input"].calls


def test_pressing_play_without_playback_is_not_success(agent: dict[str, Any]) -> None:
    agent["input"].player = None  # the press "works" but nothing plays
    out = agent["router"].handle("Play Pink Floyd")
    assert out is not None and out.result.status == "failed"
    assert "didn't start playing" in out.message
    assert agent["signals"] and agent["signals"][-1][0] == "tool_failure"


def test_no_result_is_reported_and_becomes_an_improvement_signal(agent: dict[str, Any]) -> None:
    agent["input"].labels = ["Search"]
    out = agent["router"].handle("Play Pink Floyd")
    assert out is not None and "couldn't find something to play" in out.message
    assert agent["signals"][-1][2] == "spotify_play_query"


def test_blocked_spotify_refuses_before_touching_anything(agent: dict[str, Any]) -> None:
    agent["control"].set_access("com.spotify.client", None)
    out = agent["router"].handle("Play Pink Floyd")
    assert out is not None and out.message == "Spotify isn't allowed. Enable it in Permissions."
    assert agent["opened"] == [] and agent["input"].calls == []


def test_ask_every_time_needs_approval_then_runs(agent: dict[str, Any]) -> None:
    from tests.test_cdi import approve

    agent["control"].set_access("com.spotify.client", "confirm")
    first = agent["router"].handle("Play Pink Floyd", execution_id="t1")
    assert first is not None and first.result.status == "confirmation_required"
    assert agent["opened"] == []
    cid = agent["router"].take_confirmation("t1")
    approve(agent, cid)
    done = agent["router"].confirm(cid)
    assert done is not None and done.status == "ok" and agent["opened"]


def test_spotify_search_shows_results(agent: dict[str, Any]) -> None:
    out = agent["router"].handle("Search for Interstellar soundtrack")
    assert out is not None and out.message == "Showing Interstellar soundtrack in Spotify."
    assert agent["opened"] == [("com.spotify.client", "spotify:search:Interstellar%20soundtrack")]


def test_multi_step_open_search_and_play(agent: dict[str, Any]) -> None:
    out = agent["router"].handle("Open Spotify, search for Pink Floyd and play something")
    assert out is not None and out.result.status == "ok" and out.message.startswith("Playing ")
    assert agent["opened"][0] == ("com.spotify.client", None)


# -------------------------------------------------- mouse / keyboard


def _approve_all(agent: dict[str, Any], out: Any, turn: str) -> Any:
    """Keyboard is HIGH: every keystroke step needs the owner's approval;
    each approval resumes the task from that step."""

    from tests.test_cdi import approve

    router = agent["router"]
    cid = router.take_confirmation(turn)
    for _ in range(6):
        if out is None or out.result.status != "confirmation_required":
            return out
        approve(agent, cid)
        result = router.confirm(cid)
        cid = result.confirmation_id if result is not None else None
        out = type("O", (), {"result": result})()
    return out


def test_textedit_workflow_asks_for_keyboard_then_types_and_verifies(agent: dict[str, Any]) -> None:
    out = agent["router"].handle("Open TextEdit, press cmd+n and type Hello from Sam", execution_id="t")
    assert out is not None and out.result.status == "confirmation_required"  # HIGH: asks
    assert not any(c[0] == "type" for c in agent["input"].calls)
    final = _approve_all(agent, out, "t")
    assert final.result.status == "ok"
    assert ("type", "Hello from Sam") in agent["input"].calls


def test_typing_that_does_not_appear_is_not_success(agent: dict[str, Any]) -> None:
    fake = agent["input"]
    fake.type_text = lambda text: fake.calls.append(("type", text))  # type: ignore[method-assign]
    out = agent["router"].handle("Type hello there", execution_id="t")
    final = _approve_all(agent, out, "t")
    assert final.result.status == "failed" and ("type", "hello there") in fake.calls


def test_never_types_into_a_password_field(agent: dict[str, Any]) -> None:
    agent["input"].secure = True
    out = agent["router"].handle("Type hunter2")
    assert out is not None and "password field" in out.message  # refused before asking
    assert not any(c[0] == "type" for c in agent["input"].calls)


def test_structured_click_verifies_the_window_changed(agent: dict[str, Any]) -> None:
    out = agent["router"].handle("Click Search")
    assert out is not None and out.result.status == "ok" and out.message == "Clicked."
    assert ("press", "Search", False) in agent["input"].calls
    agent["input"].changes_on_click = False
    again = agent["router"].handle("Click Search")
    assert again is not None and again.result.status == "failed" and "nothing changed" in again.message


def test_open_is_verified_by_the_running_app(agent: dict[str, Any]) -> None:
    agent["input"].running_apps = set()
    out = agent["router"].handle("Open Spotify")
    assert out is not None and out.message == "Spotify didn't open."


# ----------------------------------------------------- AX helpers (pure)


def _el(i: int, role: str, title: str = "", desc: str = "", value: str = "") -> UiElement:
    return UiElement(i, role, "", title, desc, value, 0, 0, 10, 10, 1)


def test_ax_matching_prefers_exact_labels_and_skips_password_fields() -> None:
    elements = [
        _el(0, "AXButton", desc="Search settings"),
        _el(1, "AXButton", desc="Search"),
        _el(2, "AXSecureTextField", title="Password"),
        _el(3, "AXButton", desc="Play Pink Floyd"),
        _el(4, "AXButton", desc="Play Comfortably Numb by Pink Floyd"),
    ]
    assert best_match(elements, "search") == elements[1]
    assert best_match(elements, "password", frozenset({"AXSecureTextField"})) is None
    assert play_button(elements, "Pink Floyd") == elements[3]
    assert play_button(elements, "nothing like it") == elements[3]
    assert signature(elements) != signature(elements[:2])


# ------------------------------------------- Access & Permissions routes


def _apps_bridge(tmp_path: Any) -> Any:
    from sam.apps.access import InMemoryAppAccessStore
    from sam.apps.catalog import AppCatalog
    from sam.apps.launcher import MacLauncher
    from sam.apps.service import AppControl
    from tests.desktop_support import Bridge, StubAgent
    from tests.test_app_control import Recorder, make_app

    apps = tmp_path / "Applications"
    apps.mkdir()
    make_app(apps, "TextEdit", "com.apple.TextEdit")
    make_app(apps, "Notes", "com.apple.Notes")
    bridge = Bridge(agent=StubAgent())
    runtime = bridge.runtime
    runtime.app_control = AppControl(
        engine=runtime.permissions,
        grants=runtime.grants,
        store=InMemoryAppAccessStore(),
        catalog=AppCatalog(roots=(apps,)),
        launcher=MacLauncher(run=Recorder()),
        principal=runtime.principal,
        clock=runtime.clock,
    )
    runtime.app_control.sync_grants()
    return bridge


def test_test_button_reports_working_or_the_exact_missing_requirement(tmp_path: Any, monkeypatch: Any) -> None:
    from sam.apps import os_permissions

    bridge = _apps_bridge(tmp_path)
    blocked = bridge.post("/apps/test", {"target": "com.apple.TextEdit"}).json()
    assert blocked == {"status": "blocked", "message": "TextEdit is blocked. Allow it first."}
    bridge.post("/apps/access", {"bundle_id": "com.apple.TextEdit", "state": "allowed"})
    assert bridge.post("/apps/test", {"target": "com.apple.TextEdit"}).json()["message"] == "Working."
    bridge.post("/apps/access", {"bundle_id": "com.apple.Notes", "state": "confirm_required"})
    asks = bridge.post("/apps/test", {"target": "com.apple.Notes"}).json()
    assert asks["status"] == "working" and "asks you first" in asks["message"]
    missing = bridge.post("/apps/test", {"target": "com.example.nothere"}).json()
    assert missing["status"] == "not_installed"
    monkeypatch.setattr(os_permissions, "accessibility_granted", lambda: False)
    ax = bridge.post("/apps/test", {"target": "accessibility"}).json()
    assert ax == {"status": "needs", "message": "macOS permission needed: turn on Sam in Accessibility."}
    monkeypatch.setattr(os_permissions, "accessibility_granted", lambda: True)
    assert bridge.post("/apps/test", {"target": "accessibility"}).json()["status"] == "working"
    # Closed input: no paths, no shell, no unknown permission names.
    for bad in ("../etc", "full_disk_access", "a b", "x" * 200):
        assert bridge.post("/apps/test", {"target": bad}).status_code == 422
    assert bridge.client.post("/desktop/v1/apps/test", json={"target": "accessibility"}).status_code in (401, 403)


def test_block_applies_immediately_without_restart(tmp_path: Any) -> None:
    bridge = _apps_bridge(tmp_path)
    bridge.post("/apps/access", {"bundle_id": "com.apple.TextEdit", "state": "allowed"})
    control = bridge.runtime.app_control
    assert control.authorize("com.apple.TextEdit", "x").status == "ok"
    bridge.post("/apps/access", {"bundle_id": "com.apple.TextEdit", "state": "not_allowed"})
    assert control.authorize("com.apple.TextEdit", "x").status == "denied"


def test_presets_map_to_trusted_settings(tmp_path: Any) -> None:
    bridge = _apps_bridge(tmp_path)
    assert bridge.post("/apps", {}).json()["preset"] == "private"
    assert bridge.post("/apps/control", {"control": True, "power_user": False}).json()["preset"] == "balanced"
    assert bridge.post("/apps/control", {"power_user": True}).json()["preset"] == "power_user"
    assert bridge.post("/apps/control", {"control": False, "power_user": False}).json()["preset"] == "private"


def test_default_folders_can_be_revoked_and_stay_revoked() -> None:
    from sam.apps.access import InMemoryAppAccessStore, default_places

    store = InMemoryAppAccessStore()
    defaults = default_places()
    for name in defaults:
        store.set_place(name, None)
    assert store.places() == {}
    if defaults:
        name, path = next(iter(defaults.items()))
        store.set_place(name, path)
        assert store.places() == {name: path}


def test_a_hanging_macos_automation_check_never_blocks_the_permissions_page(monkeypatch: Any) -> None:
    import threading
    import time

    from sam.apps import os_permissions

    release = threading.Event()
    calls: list[str] = []

    def hangs(bundle_id: str) -> str:
        calls.append(bundle_id)
        release.wait(5)
        return "granted"

    monkeypatch.setattr(os_permissions, "automation_state", hangs)
    os_permissions._automation_cache.pop("com.example.hang", None)
    start = time.perf_counter()
    assert os_permissions.automation_state_bounded("com.example.hang", timeout=0.05) == "not_determined"
    assert os_permissions.automation_state_bounded("com.example.hang", timeout=0.05) == "not_determined"
    assert time.perf_counter() - start < 1.0
    assert calls == ["com.example.hang"]  # one check in flight, never a pile-up
    release.set()
    time.sleep(0.1)
    assert os_permissions.automation_state_bounded("com.example.hang", timeout=0.5) == "granted"
