"""SelfImprovementEngine, Engineering Lessons and the Capability Catalog."""

from __future__ import annotations

from pathlib import Path

import pytest

from sam.improvement.catalog import CapState
from sam.improvement.engine import (
    SEED_LESSONS,
    SelfImprovementEngine,
    WorkflowError,
    security_critical,
    seed_lessons,
)
from sam.storage.database import Database
from sam.storage.migrations import migrate
from tests.desktop_support import Bridge

OK_TESTS = {"tests": {"passed": 12, "failed": 0}}
OK_SECURITY = {"security": {"passed": 17, "failed": 0}}


def engine() -> SelfImprovementEngine:
    db = Database(":memory:")
    migrate(db)
    return SelfImprovementEngine(db)


def walk(e: SelfImprovementEngine, paths: list[str]) -> str:
    p = e.propose("Improve loading-state consistency", "frontend", "owner_request")
    e.advance(p.proposal_id, {"notes": "Create view hid errors behind Loading…"})
    e.advance(p.proposal_id, {"branch": "voice/dev-test-mode", "paths": paths})
    e.advance(p.proposal_id, {"summary": "Show the error and a retry"})
    e.advance(p.proposal_id, OK_TESTS)
    e.advance(p.proposal_id, OK_SECURITY)
    e.advance(p.proposal_id, {"build_exit": 0})
    return p.proposal_id


def test_the_workflow_runs_in_order_with_evidence_at_every_gate() -> None:
    e = engine()
    pid = walk(e, ["desktop/src/views/CreateView.tsx"])
    done = e.advance(pid, {"verified": True, "commit": "e5e7456"})
    assert done.status == "checkpointed" and not done.security_critical
    steps = [h["status"] for h in done.detail["history"]]
    assert steps == [
        "observed", "proposed", "investigating", "implementing", "testing",
        "security_regression", "building", "verifying", "checkpointed",
    ]  # fmt: skip
    with pytest.raises(WorkflowError):
        e.advance(pid)  # closed


@pytest.mark.parametrize(
    ("evidence", "reason"),
    [
        ({"branch": "main", "paths": ["a.py"]}, "development_branch_required"),
        ({"branch": "master", "paths": ["a.py"]}, "development_branch_required"),
        ({"branch": "voice/dev", "paths": []}, "changed_paths_required"),
    ],
)
def test_implementation_never_happens_on_main(evidence: dict[str, object], reason: str) -> None:
    e = engine()
    p = e.propose("Improve x", "frontend", "owner_request")
    e.advance(p.proposal_id)
    with pytest.raises(WorkflowError, match=reason):
        e.advance(p.proposal_id, evidence)


def test_failing_tests_security_or_build_block_the_workflow() -> None:
    e = engine()
    p = e.propose("Improve x", "frontend", "owner_request")
    e.advance(p.proposal_id)
    e.advance(p.proposal_id, {"branch": "dev/x", "paths": ["desktop/src/a.tsx"]})
    e.advance(p.proposal_id, {"summary": "s"})
    with pytest.raises(WorkflowError, match="tests_must_pass"):
        e.advance(p.proposal_id, {"tests": {"passed": 10, "failed": 1}})
    e.advance(p.proposal_id, OK_TESTS)
    with pytest.raises(WorkflowError, match="security_regression_must_pass"):
        e.advance(p.proposal_id, {"security": {"passed": 16, "failed": 1}})
    e.advance(p.proposal_id, OK_SECURITY)
    with pytest.raises(WorkflowError, match="build_must_succeed"):
        e.advance(p.proposal_id, {"build_exit": 1})
    e.advance(p.proposal_id, {"build_exit": 0})
    with pytest.raises(WorkflowError, match="verification_required"):
        e.advance(p.proposal_id, {"verified": False, "commit": "abc1234"})


@pytest.mark.parametrize(
    "path",
    [
        "src/sam/permissions/engine.py",
        "src/sam/memory/sanitization.py",
        "src/sam/lifememory/policy.py",
        "src/sam/storage/audit.py",
        "src/sam/voice_identity/verifier.py",
        "desktop/src-tauri/capabilities/default.json",
        "src/sam/improvement/engine.py",
    ],
)
def test_security_critical_changes_wait_for_owner_review(path: str) -> None:
    assert security_critical([path])
    e = engine()
    pid = walk(e, [path])
    with pytest.raises(WorkflowError, match="needs_security_review"):
        e.advance(pid, {"verified": True, "commit": "abc1234"})
    assert e.get(pid).status == "needs_security_review"  # type: ignore[union-attr]
    e.owner_security_review(pid, approved=True)
    assert e.advance(pid, {"verified": True, "commit": "abc1234"}).status == "checkpointed"
    rejected = walk(e, [path])
    with pytest.raises(WorkflowError):
        e.advance(rejected, {"verified": True, "commit": "abc1234"})
    assert e.owner_security_review(rejected, approved=False).status == "rejected"


def test_repeated_friction_opens_one_proposal() -> None:
    e = engine()
    for _ in range(2):
        assert e.record_signal("tool_failure", "cdi", "spotify.next", "Spotify next fails") is None
    first = e.record_signal("tool_failure", "cdi", "spotify.next", "Spotify next fails")
    again = e.record_signal("tool_failure", "cdi", "spotify.next", "Spotify next fails")
    assert first is not None and again is not None and first.proposal_id == again.proposal_id
    assert first.detail["occurrences"] == 3
    assert e.record_signal("owner_correction", "voice", "persian", "Persian voice") is not None
    with pytest.raises(WorkflowError):
        e.record_signal("model_said_so", "x", "y", "z")


def test_engineering_lessons_are_separate_and_found_again() -> None:
    e = engine()
    seed_lessons(e)
    seed_lessons(e)  # idempotent
    assert len(e.lessons()) == len(SEED_LESSONS)
    related = e.related_lessons("Loading state never ends in the desktop bridge view", "desktop-bridge")
    assert related and related[0].lesson_id == "les-bridge-post-body"
    proposal = e.propose("Fix TCC grants lost after rebuild signing", "macos-signing", "owner_request")
    assert "les-adhoc-tcc-reset" in proposal.detail["related_lessons"]
    tables = {r[0] for r in e._db.query("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "engineering_lessons" in tables and "life_memories" in tables  # different tables


def test_owner_improvement_requests_open_proposals_not_actions() -> None:
    bridge = Bridge()
    reply = bridge.post("/chat", {"message": "Sam, improve your Persian voice."}).json()
    assert reply["status"] == "ok" and reply["reply"].startswith("I've opened an improvement proposal")
    assert "voice" in reply["reply"].lower()
    assert bridge.agent.messages == []  # no model call, nothing executed
    ordinary = bridge.post("/chat", {"message": "Improve this paragraph for me."}).json()
    assert ordinary["reply"] == "hi there"  # an ordinary task goes to the model
    status = bridge.post("/improvement", {}).json()
    assert status["proposals"][0]["status"] == "proposed"
    assert status["proposals"][0]["area"] == "voice"
    states = {c["key"]: c["state"] for c in status["capabilities"]}
    assert states["web_research"] == "unavailable" and states["memory"] == "available"
    assert states["reflection_memory"] == "needs_configuration"
    assert {lesson["lesson_id"] for lesson in status["lessons"]} >= {"les-bridge-post-body"}


def test_capability_catalog_reflects_live_configuration() -> None:
    bridge = Bridge()
    catalog = bridge.runtime.capabilities
    assert catalog.get("reflection_memory").state is CapState.NEEDS_CONFIGURATION  # type: ignore[union-attr]
    bridge.runtime.owner_settings.set_choice("memory.personal_reflection", "on")
    assert catalog.get("reflection_memory").state is CapState.AVAILABLE  # type: ignore[union-attr]
    assert catalog.match("can you check my calendar").key == "calendar"  # type: ignore[union-attr]


def test_the_trusted_cli_advances_a_proposal_only_with_evidence(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    import json

    from sam.storage.paths import DATABASE_NAME
    from sam.system import cli
    from tests.storage_support import durable_settings

    tmp_path.mkdir(mode=0o700, exist_ok=True)
    db = Database(tmp_path / DATABASE_NAME)
    migrate(db)
    proposal = SelfImprovementEngine(db).propose("Improve loading states", "frontend", "owner_request")
    db.close()
    settings = durable_settings(tmp_path)

    def run(*argv: str) -> dict[str, object]:
        code = cli.main(list(argv), settings=settings)
        out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
        out["_code"] = code
        return out

    pid = proposal.proposal_id
    assert run("improvement-advance", pid, "--evidence", '{"notes": "x"}')["state"] == "investigating"
    refused = run("improvement-advance", pid, "--evidence", '{"branch": "main", "paths": ["a.tsx"]}')
    assert refused["status"] == "rejected" and refused["_code"] == 1
    assert run("improvement-advance", pid, "--evidence", "[1]")["status"] == "rejected"
    assert run("improvement-advance", pid, "--evidence", '{"branch": "dev/x", "paths": ["desktop/src/a.tsx"]}')["state"] == "implementing"
    listed = run("improvement-list")
    assert listed["proposals"][0]["status"] == "implementing"  # type: ignore[index]
    lesson = run("lesson-add", "--area", "frontend", "--issue", "Ad-hoc loading text", "--root-cause", "r", "--fix", "f")
    assert str(lesson["lesson_id"]).startswith("les-")
