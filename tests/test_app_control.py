"""Owner-approved Mac application control.

Every action goes through the PermissionEngine with APPLICATION grants that
exist only for apps the owner allowed. Commands are parsed deterministically;
a local-model proposal is only data and is validated the same way. Nothing is
launched in these tests: the launcher records its fixed ``/usr/bin/open``
arguments instead.
"""

from __future__ import annotations

import plistlib
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from sam.agent.models import AgentRequest
from sam.apps.access import InMemoryAppAccessStore, valid_place
from sam.apps.agent import AppCommandAgent
from sam.apps.catalog import AppCatalog
from sam.apps.commands import AppCommandRouter
from sam.apps.launcher import MacLauncher, valid_url
from sam.apps.service import AppControl
from sam.permissions.audit import InMemoryAuditSink
from sam.permissions.confirmation import InMemoryConfirmationProvider
from sam.permissions.engine import PermissionEngine
from sam.permissions.models import Principal, PrincipalKind
from sam.permissions.store import InMemoryPermissionStore
from tests.desktop_support import StubAgent

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
OWNER = Principal(kind=PrincipalKind.USER, id="owner")


def make_app(root: Path, name: str, bundle_id: str) -> None:
    contents = root / f"{name}.app" / "Contents"
    contents.mkdir(parents=True)
    with (contents / "Info.plist").open("wb") as handle:
        plistlib.dump({"CFBundleIdentifier": bundle_id, "CFBundleName": name}, handle)


class Recorder:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def __call__(self, args: list[str], **_: Any) -> Any:
        self.calls.append(args)
        return type("Done", (), {"returncode": 0})()


@pytest.fixture
def rig(tmp_path: Path) -> dict[str, Any]:
    apps = tmp_path / "Applications"
    apps.mkdir()
    make_app(apps, "Finder", "com.apple.finder")
    make_app(apps, "Visual Studio Code", "com.microsoft.VSCode")
    make_app(apps, "Safari", "com.apple.Safari")
    make_app(apps, "Preview", "com.apple.Preview")
    make_app(apps, "Mail", "com.apple.mail")
    (apps / "NotAnApp").mkdir()
    grants = InMemoryPermissionStore()
    confirmations = InMemoryConfirmationProvider()
    engine = PermissionEngine(
        store=grants,
        confirmation_provider=confirmations,
        audit_sink=InMemoryAuditSink(),
        clock=lambda: NOW,
    )
    store = InMemoryAppAccessStore()
    project = Path.home() / "Documents"  # an existing folder inside home
    store.set_place("Sam project", str(project))
    recorder = Recorder()
    control = AppControl(
        engine=engine,
        grants=grants,
        store=store,
        catalog=AppCatalog(roots=(apps,)),
        launcher=MacLauncher(run=recorder),
        principal=OWNER,
        clock=lambda: NOW,
    )
    return {
        "control": control,
        "recorder": recorder,
        "grants": grants,
        "confirmations": confirmations,
    }


def test_discovery_reads_bundles_without_recursion(rig: dict[str, Any]) -> None:
    apps = rig["control"].catalog.apps()
    assert set(apps) == {
        "com.apple.finder",
        "com.microsoft.VSCode",
        "com.apple.Safari",
        "com.apple.Preview",
        "com.apple.mail",
    }
    assert apps["com.microsoft.VSCode"].name == "Visual Studio Code"


def test_not_allowed_apps_are_denied_and_never_launched(rig: dict[str, Any]) -> None:
    result = rig["control"].launch("com.microsoft.VSCode")
    assert result.status == "denied"
    assert rig["recorder"].calls == []


def test_allowed_app_launches_with_fixed_arguments_and_no_repeat_prompt(
    rig: dict[str, Any],
) -> None:
    control = rig["control"]
    control.set_access("com.microsoft.VSCode", "allowed")
    for _ in range(2):
        assert control.launch("com.microsoft.VSCode").status == "ok"
    assert rig["recorder"].calls == [
        ["/usr/bin/open", "-b", "com.microsoft.VSCode"],
        ["/usr/bin/open", "-b", "com.microsoft.VSCode"],
    ]


def test_confirm_required_apps_always_ask(rig: dict[str, Any]) -> None:
    control = rig["control"]
    control.set_access("com.apple.Safari", "confirm")
    result = control.launch("com.apple.Safari")
    assert result.status == "confirmation_required" and result.confirmation_id
    assert rig["recorder"].calls == []


def test_revoking_access_removes_the_grant(rig: dict[str, Any]) -> None:
    control = rig["control"]
    control.set_access("com.microsoft.VSCode", "allowed")
    control.set_access("com.microsoft.VSCode", None)
    assert control.launch("com.microsoft.VSCode").status == "denied"


def test_unknown_apps_are_not_found(rig: dict[str, Any]) -> None:
    assert rig["control"].launch("com.evil.app").status == "not_found"


@pytest.mark.parametrize(
    ("text", "bundle", "target"),
    [
        ("Open VS Code", "com.microsoft.VSCode", None),
        ("Sam, please open Finder", "com.apple.finder", None),
        ("launch Preview.", "com.apple.Preview", None),
        ("فایندر رو باز کن", "com.apple.finder", None),
        ("وی اس کد رو باز کن", "com.microsoft.VSCode", None),
        ("Open my Sam project in VS Code", "com.microsoft.VSCode", "PROJECT"),
        ("پروژه Sam رو در VS Code باز کن", "com.microsoft.VSCode", "PROJECT"),
        ("پروژه‌ی سام رو با وی اس کد باز کن", "com.microsoft.VSCode", "PROJECT"),
        ("open my Downloads folder", "com.apple.finder", "DOWNLOADS"),
        ("go to example.com", "com.apple.Safari", "https://example.com"),
        (
            "open https://example.com/docs in Safari",
            "com.apple.Safari",
            "https://example.com/docs",
        ),
    ],
)
def test_commands_parse_to_one_validated_action(
    rig: dict[str, Any], text: str, bundle: str, target: str | None
) -> None:
    router = AppCommandRouter(rig["control"])
    parsed = router.parse(text)
    assert isinstance(parsed, tuple)
    assert parsed[0] == bundle
    if target == "PROJECT":
        assert parsed[1] == str(valid_place(str(Path.home() / "Documents")))
    elif target == "DOWNLOADS":
        if not (Path.home() / "Downloads").is_dir():
            pytest.skip("no Downloads folder here")
        assert parsed[1] == str((Path.home() / "Downloads").resolve())
    else:
        assert parsed[1] == target


@pytest.mark.parametrize(
    "text",
    [
        "What's the weather?",
        "Tell me about the open source movement",
        "سلام سام",
        "Could you play a music from my Spotify?",
    ],
)
def test_ordinary_sentences_are_not_commands(rig: dict[str, Any], text: str) -> None:
    assert AppCommandRouter(rig["control"]).parse(text) is None


def test_model_proposal_is_validated_like_any_request(rig: dict[str, Any]) -> None:
    control = rig["control"]
    control.set_access("com.apple.Preview", "allowed")
    proposals = iter(
        [
            {"name": "open_application", "arguments": {"app": "Preview"}},
            {"name": "run_shell", "arguments": {"cmd": "rm -rf ~"}},
            {"name": "open_application", "arguments": {"app": "Mail"}},
        ]
    )
    router = AppCommandRouter(control, proposer=lambda *_: next(proposals))
    ok = router.handle("open the thing I use for PDFs")
    assert ok is not None and ok.result.status == "ok"
    bad = router.handle("open the thing that deletes stuff")
    assert bad is not None and bad.result.status == "not_found"
    mail = router.handle("open the mail thing")  # proposed, but never allowed
    assert mail is not None and mail.result.status == "denied"
    assert rig["recorder"].calls == [["/usr/bin/open", "-b", "com.apple.Preview"]]


def test_agent_wrapper_answers_commands_and_passes_everything_else(
    rig: dict[str, Any],
) -> None:
    control = rig["control"]
    control.set_access("com.microsoft.VSCode", "allowed")
    inner = StubAgent("model reply")
    log: list[tuple[str, str, str]] = []
    agent = AppCommandAgent(inner, AppCommandRouter(control), lambda *a: log.append(a))
    opened = agent.execute(AgentRequest(message="Open VS Code"))
    assert opened.message == "Opened Visual Studio Code." and inner.messages == []
    assert log == [("apps", "Opened Visual Studio Code", "completed")]
    fa = agent.execute(
        AgentRequest(message="وی اس کد رو باز کن"), response_language="fa"
    )
    assert fa.message == "Visual Studio Code رو باز کردم."
    other = agent.execute(AgentRequest(message="How are you?"))
    assert other.message == "model reply" and inner.messages == ["How are you?"]


def test_places_must_be_real_folders_inside_home() -> None:
    assert valid_place(str(Path.home())) is not None
    assert valid_place("/etc") is None
    assert valid_place(str(Path.home() / "Library")) is None
    assert valid_place(str(Path.home() / ".ssh")) is None
    assert valid_place("/nonexistent/folder") is None
    bundle = Path.home() / "Documents" / "SamAppTest" / "Fake.app"
    bundle.mkdir(parents=True, exist_ok=True)
    try:
        assert valid_place(str(bundle)) is None  # Finder would launch it
    finally:
        bundle.rmdir()


def test_launcher_rejects_bad_targets() -> None:
    recorder = Recorder()
    launcher = MacLauncher(run=recorder)
    assert not launcher.open("com.apple.Safari", "javascript:alert(1)")
    assert not launcher.open("com.apple.Safari", "file:///etc/passwd")
    assert not launcher.open("bad bundle; rm", None)
    assert not launcher.open("com.apple.Safari", "relative/path")
    assert recorder.calls == []
    assert valid_url("https://example.com") and not valid_url("ftp://x.y")


def test_symlinked_bundles_count_only_inside_system(tmp_path: Path) -> None:
    root = tmp_path / "Applications"
    root.mkdir()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    make_app(elsewhere, "Sneaky", "com.example.sneaky")
    (root / "Sneaky.app").symlink_to(elsewhere / "Sneaky.app")
    assert "com.example.sneaky" not in AppCatalog(roots=(root,)).apps()


def test_display_name_follows_the_bundle_file_name(tmp_path: Path) -> None:
    root = tmp_path / "Applications"
    root.mkdir()
    contents = root / "Visual Studio Code.app" / "Contents"
    contents.mkdir(parents=True)
    with (contents / "Info.plist").open("wb") as handle:
        plistlib.dump(
            {"CFBundleIdentifier": "com.microsoft.VSCode", "CFBundleName": "Code"},
            handle,
        )
    app = AppCatalog(roots=(root,)).apps()["com.microsoft.VSCode"]
    assert app.name == "Visual Studio Code"


def test_files_resolve_only_at_the_top_of_an_approved_place(
    rig: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    control = rig["control"]
    folder = Path.home() / "Documents"
    router = AppCommandRouter(control)
    monkeypatch.setattr(
        "sam.apps.commands.valid_place", lambda p: Path(p) if Path(p).is_dir() else None
    )
    control.store.set_place("Scratch", str(tmp_path))
    (tmp_path / "report.pdf").write_bytes(b"%PDF-1.4")
    (tmp_path / "deep").mkdir()
    (tmp_path / "deep" / "hidden.pdf").write_bytes(b"%PDF-1.4")
    parsed = router.parse("open report.pdf in Preview")
    assert parsed == ("com.apple.Preview", str(tmp_path / "report.pdf"), "report.pdf")
    assert router.parse("open deep/hidden.pdf in Preview") == "missing_target"
    assert router.parse("open ../../etc/passwd.txt in Preview") == "missing_target"
    outcome = router.handle("open ../../etc/passwd.txt in Preview")
    assert outcome is not None and outcome.result.status == "not_found"
    assert "couldn't find that file" in outcome.message
    assert router.parse("open missing.pdf") == "missing_target"  # never a URL
    assert folder.exists()


def test_confirm_required_runs_only_after_the_owner_approves(
    rig: dict[str, Any],
) -> None:
    control = rig["control"]
    control.set_access("com.apple.Safari", "confirm")
    router = AppCommandRouter(control)
    first = router.handle("open Safari", "en", execution_id="e1")
    assert first is not None and first.result.status == "confirmation_required"
    cid = router.take_confirmation("e1")
    assert (
        cid == first.result.confirmation_id and router.take_confirmation("e1") is None
    )
    assert rig["recorder"].calls == []  # nothing runs before the decision
    rig["confirmations"].decide(cid, approved=True, now=NOW)
    done = router.confirm(cid)
    assert done is not None and done.status == "ok"
    assert rig["recorder"].calls == [["/usr/bin/open", "-b", "com.apple.Safari"]]
    assert router.confirm(cid) is None  # single use


def test_declined_confirmation_never_launches(rig: dict[str, Any]) -> None:
    control = rig["control"]
    control.set_access("com.apple.Safari", "confirm")
    router = AppCommandRouter(control)
    first = router.handle("open Safari", "en", execution_id="e2")
    assert first is not None and first.result.confirmation_id
    cid = first.result.confirmation_id
    rig["confirmations"].decide(cid, approved=False, now=NOW)
    result = router.confirm(cid)
    assert result is not None and result.status == "denied"
    assert rig["recorder"].calls == []


@pytest.mark.parametrize(
    "name",
    [
        "evil.command",
        "run.sh",
        "x.app",
        "setup.pkg",
        "disk.dmg",
        "a.scpt",
        "link.webloc",
        "s.terminal",
        "w.workflow",
        "t.tool",
        "j.jar",
        "p.py",
    ],
)
def test_executable_files_are_never_opened(
    rig: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    control = rig["control"]
    control.set_access("com.apple.finder", "allowed")
    monkeypatch.setattr(
        "sam.apps.commands.valid_place", lambda p: Path(p) if Path(p).is_dir() else None
    )
    control.store.set_place("Scratch", str(tmp_path))
    (tmp_path / name).write_text("#!/bin/sh\necho pwned\n")
    router = AppCommandRouter(control)
    # Never opened, never a URL, never a model guess: "couldn't find".
    assert router.parse(f"open {name}") == "missing_target"
    router.handle(f"open {name}")
    assert all(str(tmp_path) not in " ".join(c) for c in rig["recorder"].calls)


def test_combined_app_and_place_proposal_opens_the_place_in_that_app(
    rig: dict[str, Any],
) -> None:
    control = rig["control"]
    control.set_access("com.microsoft.VSCode", "allowed")
    proposal = {
        "name": "open_place",
        "arguments": {"place": "Sam project", "app": "Visual Studio Code"},
    }
    router = AppCommandRouter(control, proposer=lambda *_: proposal)
    outcome = router.handle("open my sam work in the code editor")
    assert outcome is not None and outcome.result.status == "ok"
    assert rig["recorder"].calls[-1][:3] == [
        "/usr/bin/open",
        "-b",
        "com.microsoft.VSCode",
    ]
    bad = {"name": "open_place", "arguments": {"place": "/etc", "app": "Terminal"}}
    router = AppCommandRouter(control, proposer=lambda *_: bad)
    assert router.handle("open that thing for me") is not None
    assert len(rig["recorder"].calls) == 1  # invented place: nothing runs


def test_activity_shows_one_grouped_event_per_action() -> None:
    from sam.apps.agent import activity_entry
    from sam.apps.service import AppActionResult

    assert activity_entry(
        AppActionResult("ok", "com.apple.finder", "Finder", "Downloads")
    ) == ("Opened Downloads in Finder", "completed")
    assert activity_entry(AppActionResult("ok", "com.apple.finder", "Finder")) == (
        "Opened Finder",
        "completed",
    )
    assert activity_entry(AppActionResult("denied", "com.apple.mail", "Mail")) == (
        "Open Mail",
        "denied",
    )


def test_open_verb_anywhere_with_one_named_app(
    rig: dict[str, Any], tmp_path: Path
) -> None:
    make_app(tmp_path / "Applications", "Spotify", "com.spotify.client")
    control = rig["control"]
    control.catalog = AppCatalog(roots=(tmp_path / "Applications",))
    router = AppCommandRouter(control)
    said = "I want to tell you you can access to my Spotify app in my Mac. Open it."
    assert router.parse(said) == ("com.spotify.client", None, None)
    outcome = router.handle(said)
    assert outcome is not None and outcome.result.status == "denied"
    assert "isn't allowed. Enable it in Permissions" in outcome.message
    assert router.parse("Open it, the Preview app please") == (
        "com.apple.Preview",
        None,
        None,
    )
    assert (
        router.parse("Open Spotify or Safari, whichever") is not None
    )  # explicit verb first
    assert router._mentioned_app("Spotify and Safari, open one") is None  # ambiguous


def test_agent_tells_the_model_it_can_open_apps(rig: dict[str, Any]) -> None:
    from sam.apps.agent import APP_CAPABILITY_NOTE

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
            seen.append(context)
            from sam.agent.models import AgentResponse

            return AgentResponse(message="ok", execution_id=execution_id)

    agent = AppCommandAgent(ContextAgent(), AppCommandRouter(rig["control"]))
    agent.execute(AgentRequest(message="How are you?"))
    assert seen == [[APP_CAPABILITY_NOTE]]


@pytest.mark.parametrize(
    "text",
    [
        "Open a new note about my calendar",
        "Please open the preview of the report and mail it",
    ],
)
def test_everyday_words_never_launch_an_app_deterministically(
    rig: dict[str, Any], text: str
) -> None:
    # Not resolved by the parser; at most a validated, allowed-only proposal.
    assert not isinstance(AppCommandRouter(rig["control"]).parse(text), tuple)


@pytest.mark.parametrize(
    "text", ["Open software.", "Open it", "Sam, open an app", "یه برنامه باز کن"]
)
def test_vague_requests_ask_instead_of_letting_a_model_guess(
    rig: dict[str, Any], text: str
) -> None:
    calls: list[str] = []

    def proposer(said: str, apps: list[str], places: list[str]) -> dict[str, Any]:
        calls.append(said)
        return {"name": "open_application", "arguments": {"app": "Finder"}}

    outcome = AppCommandRouter(rig["control"], proposer).handle(text)
    assert outcome is not None and outcome.result.status == "not_found"
    assert calls == []
    assert outcome.message in {"Which app should I open?", "کدوم برنامه رو باز کنم؟"}


def test_descriptive_requests_still_reach_the_model() -> None:
    from sam.apps.commands import grounded_request

    assert grounded_request("Open the app I use to read PDF documents.")
    assert grounded_request("Bring up the application for browsing websites.")


def test_app_command_turns_are_marked_so_no_knowledge_is_cited(
    rig: dict[str, Any],
) -> None:
    router = AppCommandRouter(rig["control"])
    agent = AppCommandAgent(lambda: None, router)  # type: ignore[arg-type]
    agent.execute(AgentRequest(message="Open Finder"), "turn-1")
    assert router.handled("turn-1") is True
    assert router.handled("turn-1") is False  # consumed once
