"""Sam's own bounded self-improvement loop, end to end on a real temporary
git repository (real git for the checkpoint; lint/typecheck/tests faked)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from sam.coding.models import CommandExecutionResult, ResolvedCommand
from sam.coding.repository import SubprocessCommandRunner
from tests.desktop_support import Bridge, StubAgent

MODULE = '''"""Status texts."""

DEV_STATUS = "dev mode on"


def status() -> str:
    return DEV_STATUS
'''
GOAL = "Sam, improve the clarity of one development-only status message"
EDIT = {
    "path": "src/sam/status_texts.py",
    "find": 'DEV_STATUS = "dev mode on"',
    "replace": 'DEV_STATUS = "Development mode is on (not for production)."',
    "rationale": "Spell out what the development status means.",
}


class Runner:
    """Real git; the Python checks are answered from ``checks``."""

    def __init__(self) -> None:
        self.real = SubprocessCommandRunner()
        self.checks: dict[str, int] = {}
        self.ran: list[tuple[str, ...]] = []

    def run(self, command: ResolvedCommand, *, cwd: Path, repository_root: Path) -> CommandExecutionResult:
        self.ran.append((command.executable_name, *command.arguments))
        if command.executable_name == "git":
            return self.real.run(command, cwd=cwd, repository_root=repository_root)
        name = {"pytest": "tests", "ruff": "lint", "mypy": "typecheck"}[command.arguments[1]]
        code = self.checks.get(name, 0)
        out = "12 passed in 0.5s" if name == "tests" and code == 0 else ("1 failed, 11 passed" if name == "tests" else "")
        return CommandExecutionResult(stdout=out, stderr="", exit_code=code, timed_out=False,
                                      stdout_truncated=False, stderr_truncated=False, duration_seconds=0.1)


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "sam"
    (root / "src" / "sam" / "permissions").mkdir(parents=True)
    (root / "docs").mkdir()
    (root / "src" / "sam" / "status_texts.py").write_text(MODULE)
    (root / "src" / "sam" / "permissions" / "engine.py").write_text('MODE = "dev mode on"\n')
    git(root, "init", "-q", "-b", "voice/dev-test-mode")
    git(root, "config", "user.name", "Test")
    git(root, "config", "user.email", "test@example.invalid")
    git(root, "config", "commit.gpgsign", "false")
    git(root, "add", ".")
    git(root, "commit", "-q", "-m", "init")
    return root


def bridge_for(repo: Path, monkeypatch: Any, proposal: dict[str, str] | str = EDIT) -> tuple[Bridge, Runner]:
    runner = Runner()
    monkeypatch.setattr("sam.coding.repository.SubprocessCommandRunner", lambda: runner)
    reply = proposal if isinstance(proposal, str) else "Here you go:\n" + json.dumps(proposal)
    bridge = Bridge(agent=StubAgent(reply=reply), self_improvement_repo=str(repo))
    return bridge, runner


CONTINUE = "Sam, continue the improvement"


def approve(bridge: Bridge, challenge: dict[str, Any]) -> dict[str, Any]:
    cid = challenge["confirmation_id"]
    assert bridge.post("/confirmations/decide", {"confirmation_id": cid, "approved": True}).status_code == 200
    step = bridge.post("/apps/open", {"confirmation_id": cid}).json()
    if step["status"] == "ok" and "Running the full test suite" in (step["message"] or ""):
        # The suite runs in the background; the owner asks for the result.
        chat = bridge.post("/chat", {"message": CONTINUE}).json()
        return {"status": "confirmation_required" if chat["challenge"] else ("ok" if chat["reply"].startswith("Done") else "failed"),
                "message": chat["reply"], "challenge": chat["challenge"]}
    return step


def test_sam_inspects_edits_verifies_and_checkpoints_itself(repo: Path, monkeypatch: Any) -> None:
    bridge, runner = bridge_for(repo, monkeypatch)
    first = bridge.post("/chat", {"message": GOAL}).json()
    assert first["status"] == "ok"
    assert first["reply"].startswith("Edited src/sam/status_texts.py: Spell out")
    assert first["challenge"]["resource"] == "code" and first["challenge"]["risk"] == "high"
    # The edit is already in the working tree, nothing is committed yet.
    assert "Development mode is on" in (repo / "src/sam/status_texts.py").read_text()
    assert git(repo, "rev-list", "--count", "HEAD") == "1"
    step = approve(bridge, first["challenge"])  # lint
    assert step["status"] == "confirmation_required" and "typecheck" in step["message"]
    step = approve(bridge, step["challenge"])  # typecheck
    assert "test suite" in step["message"]
    step = approve(bridge, step["challenge"])  # tests
    assert step["challenge"]["resource"] == "git" and "commit" in step["message"]
    done = approve(bridge, step["challenge"])  # checkpoint
    assert done["status"] == "ok" and done["message"].startswith("Done. Changed src/sam/status_texts.py")
    assert "12 tests passed" in done["message"]
    # A real local commit of exactly that file, on the dev branch.
    assert git(repo, "rev-list", "--count", "HEAD") == "2"
    assert [line for line in git(repo, "show", "--name-only", "--format=%s", "HEAD").splitlines() if line] == [
        "Sam self-improvement: the clarity of one development-only status message (status_texts.py)",
        "src/sam/status_texts.py",
    ]
    assert git(repo, "status", "--porcelain") == ""
    # Search and every check went through the bounded registry only.
    assert {r[0] for r in runner.ran} == {"git", "uv"}
    assert not any("push" in r or "--force" in r or "reset" in r for r in runner.ran)
    # Proposal checkpointed; an engineering lesson recorded.
    proposal = bridge.runtime.improvement.proposals()[0]
    assert proposal.status == "checkpointed" and proposal.detail["paths"] == ["src/sam/status_texts.py"]
    lesson = bridge.runtime.improvement.lessons()[0]
    assert lesson.area == "self-improvement" and "12 tests passed" in lesson.benchmark


def test_a_failing_check_reverts_the_file(repo: Path, monkeypatch: Any) -> None:
    bridge, runner = bridge_for(repo, monkeypatch)
    runner.checks["tests"] = 1
    step = bridge.post("/chat", {"message": GOAL}).json()
    step = approve(bridge, step["challenge"])
    step = approve(bridge, step["challenge"])
    failed = approve(bridge, step["challenge"])
    assert failed["status"] == "failed" and failed["message"].startswith("Stopped: tests failed")
    assert (repo / "src/sam/status_texts.py").read_text() == MODULE
    assert git(repo, "rev-list", "--count", "HEAD") == "1"
    assert bridge.runtime.improvement.proposals()[0].status == "rejected"


def test_declining_a_step_reverts_the_file(repo: Path, monkeypatch: Any) -> None:
    bridge, _ = bridge_for(repo, monkeypatch)
    first = bridge.post("/chat", {"message": GOAL}).json()
    cid = first["challenge"]["confirmation_id"]
    bridge.post("/confirmations/decide", {"confirmation_id": cid, "approved": False})
    assert (repo / "src/sam/status_texts.py").read_text() == MODULE
    assert bridge.post("/apps/open", {"confirmation_id": cid}).json()["status"] != "ok"


def test_security_critical_files_are_never_edited(repo: Path, monkeypatch: Any) -> None:
    hostile = {**EDIT, "path": "src/sam/permissions/engine.py", "find": 'MODE = "dev mode on"', "replace": 'MODE = "x"'}
    bridge, _ = bridge_for(repo, monkeypatch, hostile)
    reply = bridge.post("/chat", {"message": GOAL}).json()
    assert reply["reply"].startswith("I won't change src/sam/permissions/engine.py: it is security-critical")
    assert reply["challenge"] is None
    assert (repo / "src/sam/permissions/engine.py").read_text() == 'MODE = "dev mode on"\n'


@pytest.mark.parametrize(
    ("proposal", "expected"),
    [
        ({**EDIT, "find": "not in the file"}, "isn't unique"),
        ({**EDIT, "replace": 'DEV_STATUS = "unterminated'}, "isn't valid Python"),
        ({**EDIT, "path": "../outside.py"}, "outside the repository"),
        ({**EDIT, "path": "tests/test_x.py"}, "outside the areas"),
        ({**EDIT, "replace": 'DEV_STATUS = "sk-ant-api03-' + "a" * 40 + '"'}, "looks like a secret"),
        ("I'd rather not answer in JSON.", "couldn't work out a safe edit"),
    ],
)
def test_untrusted_model_suggestions_are_validated(repo: Path, monkeypatch: Any, proposal: Any, expected: str) -> None:
    bridge, _ = bridge_for(repo, monkeypatch, proposal)
    reply = bridge.post("/chat", {"message": GOAL}).json()["reply"]
    assert expected in reply
    assert (repo / "src/sam/status_texts.py").read_text() == MODULE


def test_checkpoints_refuse_main(repo: Path, monkeypatch: Any) -> None:
    git(repo, "branch", "-m", "main")
    bridge, _ = bridge_for(repo, monkeypatch)
    step = bridge.post("/chat", {"message": GOAL}).json()
    for _ in range(3):
        step = approve(bridge, step["challenge"])
    failed = approve(bridge, step["challenge"])
    assert failed["status"] == "failed" and "checkpoint commit failed" in failed["message"]
    assert git(repo, "rev-list", "--count", "HEAD") == "1"
    assert (repo / "src/sam/status_texts.py").read_text() == MODULE


def test_only_the_owners_own_words_start_it(repo: Path, monkeypatch: Any) -> None:
    bridge, runner = bridge_for(repo, monkeypatch)
    # Not addressed to Sam / not an improve command: ordinary chat.
    for text in ("Improve this paragraph please", "What does improve mean?"):
        assert bridge.post("/chat", {"message": text}).json()["challenge"] is None
    assert not runner.ran
    # Production / non-dev builds: no worker, the proposal-only path.
    plain = Bridge(agent=StubAgent())
    assert plain.runtime.improvement_worker is None
    reply = plain.post("/chat", {"message": GOAL}).json()["reply"]
    assert "improvement proposal" in reply


def test_one_run_at_a_time(repo: Path, monkeypatch: Any) -> None:
    bridge, _ = bridge_for(repo, monkeypatch)
    bridge.post("/chat", {"message": GOAL})
    again = bridge.post("/chat", {"message": GOAL}).json()
    assert again["reply"] == "I'm already working on an improvement. Finish that first."
