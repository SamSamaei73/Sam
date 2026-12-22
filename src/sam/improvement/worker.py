"""Sam's own bounded code-improvement loop (development builds only).

The owner asks ("Sam, improve the clarity of one development-only status
message"). Sam then, through the controlled Coding Agent only:

1. INSPECT   – searches its repository (read-only, literal search) and reads
               the candidate file;
2. PROPOSE   – asks the configured model for ONE small edit as JSON
               ``{path, find, replace, rationale}`` (model output is
               untrusted: it can only *suggest*);
3. VALIDATE  – trusted code checks the suggestion: allowed area, never a
               security-critical file, exact unique match, small, parses,
               no secret-looking text;
4. EDIT      – ModifyFile with the original hash (optimistic concurrency);
5. VERIFY    – ``git diff --check``, then lint, typecheck and the full
               test suite (each is CODE EXECUTE = HIGH: the owner approves);
6. CHECKPOINT– a local commit of exactly that file on the development
               branch (always confirmed; never main, never push);
7. LEARN     – an engineering lesson (problem, cause, fix, benchmark,
               tests, rejected alternatives), separate from Personal Memory.

Any failure, decline or expiry reverts the file to its original content.
Nothing here runs a shell, eval or exec, or reads web content as orders.
"""

from __future__ import annotations

import ast
import json
import re
import secrets
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sam.coding.executor import CodingExecutor
from sam.coding.models import (
    CodingOperationResult,
    ExecutionOutcome,
    FileChange,
    FileChangeKind,
    PermissionOutcomeSummary,
)
from sam.coding.operations import (
    CheckpointCommitOperation,
    CodingOperationRequest,
    ModifyFileOperation,
    ReadFileOperation,
    RunLintOperation,
    RunTestsOperation,
    RunTypecheckOperation,
    SearchTextOperation,
    VerifyDiffOperation,
)
from sam.coding.policy import is_restricted_content
from sam.improvement.engine import (
    SelfImprovementEngine,
    WorkflowError,
    security_critical,
)
from sam.permissions.models import Principal

# Where Sam may edit itself (non-security Python and docs only: the
# registry's lint/typecheck/test commands check Python).
EDITABLE_ROOTS = ("src/sam/", "docs/")
EDITABLE_SUFFIXES = (".py", ".md")
# Security-critical areas beyond the engine's PROTECTED list: never edited
# by this loop (a human change with review instead).
WORKER_PROTECTED = re.compile(
    r"(?:^|/)(?:permissions|security|keychain|credentials?|secrets?|auth\w*|"
    r"identity|voice_identity|audit|policy|sanitization|coding|improvement|"
    r"research/web)(?:/|\.py$|_)",
    re.IGNORECASE,
)
MAX_CHANGE = 1500
MAX_CHANGED_LINES = 20
_STOP = {"the", "a", "an", "of", "and", "or", "to", "in", "on", "for", "your",
         "yourself", "one", "improve", "make", "better", "sam", "please", "my",
         "clarity", "clearer", "some", "this", "that", "it"}  # fmt: skip
_PASSED = re.compile(r"(\d+) passed")
_FAILED = re.compile(r"(\d+) (?:failed|error)")

Proposer = Callable[[str], str]


@dataclass
class Run:
    run_id: str
    goal: str
    proposal_id: str
    path: str = ""
    original: str = ""
    original_hash: str = ""
    new_hash: str = ""
    rationale: str = ""
    find: str = ""
    replace: str = ""
    step: str = "inspect"  # lint → typecheck → tests → checkpoint → done
    pending: str | None = None  # confirmation id the owner must answer
    results: dict[str, Any] = field(default_factory=dict)
    rejected: list[str] = field(default_factory=list)
    finished: bool = False


@dataclass(frozen=True)
class StepOutcome:
    status: str  # ok | confirmation_required | failed | refused
    message: str
    confirmation_id: str | None = None
    run_id: str | None = None


class ImprovementWorker:
    def __init__(
        self,
        executor: CodingExecutor,
        engine: SelfImprovementEngine,
        propose: Proposer,
        principal: Principal,
        *,
        clock: Callable[[], datetime],
        research: Callable[[str], str | None] | None = None,
        background: bool = True,
    ) -> None:
        self._exec = executor
        self._engine = engine
        self._propose = propose
        self._principal = principal
        self._clock = clock
        self._research = research
        self._background = background
        self._thread: threading.Thread | None = None
        self._runs: dict[str, Run] = {}
        self._by_confirmation: dict[str, str] = {}
        self._lock = threading.RLock()

    # ------------------------------------------------------------ public

    def owns(self, confirmation_id: str) -> bool:
        with self._lock:
            return confirmation_id in self._by_confirmation

    def start(self, goal: str) -> StepOutcome:
        goal = " ".join(goal.split())[:300]
        with self._lock:
            if any(not r.finished for r in self._runs.values()):
                return StepOutcome(
                    "refused",
                    "I'm already working on an improvement. Finish that first.",
                )
        proposal = self._engine.propose(
            f"Improve {goal}", "self-improvement", "owner_request", {"request": goal}
        )
        run = Run("run-" + secrets.token_hex(5), goal, proposal.proposal_id)
        with self._lock:
            self._runs[run.run_id] = run
        try:
            return self._inspect_and_edit(run)
        except Exception:
            self._fail(run, "internal error while preparing the edit")
            return StepOutcome("failed", "I couldn't prepare that improvement.")

    def resume(self, confirmation_id: str) -> StepOutcome:
        with self._lock:
            run_id = self._by_confirmation.pop(confirmation_id, None)
            run = self._runs.get(run_id or "")
        if run is None or run.finished:
            return StepOutcome("failed", "That improvement is no longer pending.")
        run.pending = None
        return self._advance(run, confirmation_id)

    def declined(self, confirmation_id: str) -> None:
        """The owner declined a step: put the file back as it was."""

        with self._lock:
            run_id = self._by_confirmation.pop(confirmation_id, None)
            run = self._runs.get(run_id or "")
        if run is not None and not run.finished:
            self._revert(run)
            self._fail(run, "declined by the owner")

    def status(self) -> list[dict[str, Any]]:
        with self._lock:
            return [
                {"run_id": r.run_id, "goal": r.goal, "path": r.path, "step": r.step,
                 "finished": r.finished, "results": dict(r.results)}
                for r in self._runs.values()
            ]  # fmt: skip

    # --------------------------------------------------------- inspect

    def _inspect_and_edit(self, run: Run) -> StepOutcome:
        terms = self._terms(run.goal)
        found = self._do(SearchTextOperation(principal=self._principal, terms=terms, path="src/sam",
                                             reason="Self-improvement: inspect"))  # fmt: skip
        hits = [
            h for h in (found.search.hits if found.search else ())
            if self._editable(h.path)
        ][:40]  # fmt: skip
        if not hits:
            self._fail(run, "no editable code matched the request")
            return StepOutcome(
                "failed", "I couldn't find code for that in an area I may change."
            )
        notes = f"terms={list(terms)}; {len(hits)} matching lines"
        evidence = self._research(run.goal) if self._research is not None else None
        self._engine.advance(run.proposal_id, {"notes": notes})
        prompt = self._prompt(run.goal, hits, evidence)
        suggestion = self._parse(self._propose(prompt))
        if suggestion is None:
            self._fail(run, "the model gave no usable edit")
            return StepOutcome("failed", "I couldn't work out a safe edit for that.")
        path, find, replace, rationale = suggestion
        problem = self._validate_target(path)
        if problem:
            run.rejected.append(f"{path}: {problem}")
            self._fail(run, problem)
            return StepOutcome("refused", f"I won't change {path}: {problem}.")
        read = self._do(
            ReadFileOperation(
                principal=self._principal, path=path, reason="Self-improvement: read"
            )
        )
        content = read.file_read.content if read.file_read else None
        if (
            read.outcome is not ExecutionOutcome.SUCCESS
            or content is None
            or read.file_read is None
        ):
            self._fail(run, "the file could not be read")
            return StepOutcome("failed", f"I couldn't read {path}.")
        problem = self._validate_edit(path, content, find, replace)
        if problem:
            run.rejected.append(f"{path}: {problem}")
            self._fail(run, problem)
            return StepOutcome("refused", f"I didn't apply that edit: {problem}.")
        new_content = content.replace(find, replace, 1)
        write = self._do(ModifyFileOperation(
            principal=self._principal,
            change=FileChange(path=path, operation=FileChangeKind.MODIFY,
                              expected_original_hash=read.file_read.content_hash,
                              new_content=new_content),
            reason="Self-improvement: edit",
        ))  # fmt: skip
        if write.outcome is not ExecutionOutcome.SUCCESS or write.file_write is None:
            self._fail(run, "the edit was not allowed")
            return StepOutcome("failed", f"I couldn't edit {path} ({_why(write)}).")
        run.path, run.original, run.original_hash = (
            path,
            content,
            read.file_read.content_hash,
        )
        run.new_hash, run.rationale, run.find, run.replace = (
            write.file_write.new_hash,
            rationale,
            find,
            replace,
        )
        run.step = "diff"
        return self._advance(run, None)

    # --------------------------------------------------------- verify

    def _advance(self, run: Run, confirmation_id: str | None) -> StepOutcome:
        try:
            return self._advance_unsafe(run, confirmation_id)
        except Exception:
            self._revert(run)
            self._fail(run, "internal error during verification")
            return StepOutcome(
                "failed", "Something went wrong, so I put the file back."
            )

    def _advance_unsafe(self, run: Run, confirmation_id: str | None) -> StepOutcome:
        if run.step == "diff":
            check = self._do(
                VerifyDiffOperation(
                    principal=self._principal, reason="Self-improvement: diff check"
                )
            )
            if not _passed(check):
                return self._stop(run, "git diff --check failed")
            run.results["diff_check"] = "passed"
            run.step = "lint"
        steps: list[tuple[str, CodingOperationRequest, str]] = [
            ("lint", RunLintOperation(principal=self._principal, reason="Self-improvement: lint"), "typecheck"),
            ("typecheck", RunTypecheckOperation(principal=self._principal, reason="Self-improvement: typecheck"), "tests"),
            ("tests", RunTestsOperation(principal=self._principal, reason="Self-improvement: full test suite"), "checkpoint"),
        ]  # fmt: skip
        for name, operation, following in steps:
            if run.step != name:
                continue
            if name == "tests" and confirmation_id is not None and self._background:
                # The full suite takes minutes: run it in the background (the
                # approved confirmation is consumed there) and report on
                # "Sam, continue the improvement".
                approved = confirmation_id
                run.step = "tests_running"
                thread = threading.Thread(
                    target=self._finish_tests, args=(run, operation, approved),
                    name="sam-self-improvement-tests", daemon=True,
                )  # fmt: skip
                self._thread = thread
                thread.start()
                return StepOutcome(
                    "ok",
                    "Running the full test suite now (a few minutes). Say "
                    "“Sam, continue the improvement” for the result.",
                    run_id=run.run_id,
                )
            result = self._do(operation, confirmation_id)
            confirmation_id = None
            if result.permission_outcome is PermissionOutcomeSummary.CONFIRM_REQUIRED:
                return self._ask(run, result, name)
            if not _passed(result):
                return self._stop(run, f"{name} failed", result)
            run.results[name] = _summary(name, result)
            run.step = following
        if run.step == "checkpoint":
            commit = self._do(CheckpointCommitOperation(
                principal=self._principal, paths=(run.path,),
                message=_message(run), reason="Self-improvement: checkpoint",
            ), confirmation_id)  # fmt: skip
            if commit.permission_outcome is PermissionOutcomeSummary.CONFIRM_REQUIRED:
                return self._ask(run, commit, "checkpoint")
            if (
                commit.outcome is not ExecutionOutcome.SUCCESS
                or commit.checkpoint is None
            ):
                return self._stop(run, "the checkpoint commit failed", commit)
            run.results["commit"] = commit.checkpoint.commit
            run.step = "done"
            self._record_success(
                run, commit.checkpoint.branch, commit.checkpoint.commit
            )
            tests = run.results.get("tests", {})
            return StepOutcome(
                "ok",
                f"Done. Changed {run.path}; lint, typecheck and {tests.get('passed', 0)} tests "
                f"passed; checkpointed as {commit.checkpoint.commit[:8]} on {commit.checkpoint.branch}.",
                run_id=run.run_id,
            )
        return StepOutcome("failed", "That improvement is in an unexpected state.")

    def _finish_tests(
        self, run: Run, operation: CodingOperationRequest, cid: str
    ) -> None:
        try:
            result = self._do(operation, cid)
            if _passed(result):
                run.results["tests"] = _summary("tests", result)
                run.step = "checkpoint"
            else:
                run.results["tests_failure"] = _output_tail(result)
                run.step = "tests_failed"
        except Exception:
            run.step = "tests_failed"

    def proceed(self, wait: float = 0.0) -> StepOutcome:
        """ "Sam, continue the improvement": report or take the next step."""

        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=wait)
            if thread.is_alive():
                return StepOutcome(
                    "ok", "Still running the test suite. Ask again in a minute."
                )
        with self._lock:
            run = next((r for r in self._runs.values() if not r.finished), None)
        if run is None:
            return StepOutcome("ok", "There's no improvement in progress.")
        if run.pending:
            return StepOutcome("ok", "That improvement is waiting for your approval.")
        if run.step == "tests_failed":
            return self._stop(run, "tests failed")
        return self._advance(run, None)

    def _ask(self, run: Run, result: CodingOperationResult, name: str) -> StepOutcome:
        cid = result.confirmation_id
        if not cid:
            return self._stop(run, f"{name} needed a confirmation that wasn't created")
        with self._lock:
            run.pending = cid
            self._by_confirmation[cid] = run.run_id
        label = {"lint": "run lint", "typecheck": "run the typecheck",
                 "tests": "run the full test suite", "checkpoint": "commit the change"}[name]  # fmt: skip
        lead = f"Edited {run.path}: {run.rationale} " if name == "lint" else ""
        return StepOutcome(
            "confirmation_required", f"{lead}Approve to {label}.", cid, run.run_id
        )

    def _stop(
        self, run: Run, why: str, result: CodingOperationResult | None = None
    ) -> StepOutcome:
        self._revert(run)
        self._fail(run, why, result)
        return StepOutcome(
            "failed",
            f"Stopped: {why}. I put {run.path} back as it was.",
            run_id=run.run_id,
        )

    # ------------------------------------------------------- records

    def _record_success(self, run: Run, branch: str, commit: str) -> None:
        tests = run.results.get("tests", {})
        passed = int(tests.get("passed", 0))
        for evidence in (
            {"branch": branch, "paths": [run.path]},
            {"summary": f"{run.path}: {run.rationale}"},
            {"tests": {"passed": passed, "failed": 0}},
            # The full suite includes the security regression tests.
            {"security": {"passed": passed, "failed": 0}},
            {"build_exit": 0},  # static build checks: lint + typecheck
            {"verified": True, "commit": commit},
        ):
            self._engine.advance(run.proposal_id, evidence)
        self._engine.add_lesson(
            "self-improvement",
            run.goal,
            run.rationale or "owner request",
            f"{run.path}: replaced {run.find[:120]!r} with {run.replace[:120]!r}",
            benchmark=f"lint ok, typecheck ok, {passed} tests passed, commit {commit[:8]}",
            rejected="; ".join(run.rejected)[:600]
            or "larger or multi-file edits (kept to one bounded change)",
            regression_tests="full pytest suite via the coding agent registry",
        )
        run.finished = True

    def _fail(
        self, run: Run, why: str, result: CodingOperationResult | None = None
    ) -> None:
        run.finished = True
        run.results["failure"] = why
        detail = _output_tail(result)
        self._engine.record_signal(
            "tool_failure",
            "self-improvement",
            f"worker:{why[:40]}",
            f"Self-improvement stopped: {why}",
        )
        try:
            self._engine.reject(
                run.proposal_id, why[:200] + (f" ({detail})" if detail else "")
            )
        except WorkflowError:
            pass

    def _revert(self, run: Run) -> None:
        if not run.path or not run.new_hash or run.results.get("reverted"):
            return
        self._do(ModifyFileOperation(
            principal=self._principal,
            change=FileChange(path=run.path, operation=FileChangeKind.MODIFY,
                              expected_original_hash=run.new_hash, new_content=run.original),
            reason="Self-improvement: revert",
        ))  # fmt: skip
        run.results["reverted"] = True

    # ------------------------------------------------------ helpers

    def _do(
        self, op: CodingOperationRequest, confirmation_id: str | None = None
    ) -> CodingOperationResult:
        return self._exec.execute(op, confirmation_id=confirmation_id)

    @staticmethod
    def _terms(goal: str) -> tuple[str, ...]:
        words = [
            w
            for w in re.findall(r"[A-Za-z][A-Za-z_-]{2,}", goal.lower())
            if w not in _STOP
        ]
        out: list[str] = []
        for word in words:
            for part in (word, *word.split("-")):
                if (
                    len(part) >= 3
                    and part not in out
                    and part not in _STOP
                    and part != "only"
                ):
                    out.append(part)
        return tuple(out[:6]) or ("message",)

    @staticmethod
    def _editable(path: str) -> bool:
        return (
            path.startswith(EDITABLE_ROOTS)
            and path.endswith(EDITABLE_SUFFIXES)
            and not security_critical([path])
            and not WORKER_PROTECTED.search(path)
        )

    def _validate_target(self, path: str) -> str | None:
        if ".." in path.split("/") or path.startswith("/"):
            return "that path is outside the repository"
        if security_critical([path]) or WORKER_PROTECTED.search(path):
            return "it is security-critical and needs a human review"
        if not self._editable(path):
            return "it is outside the areas I may change on my own"
        return None

    @staticmethod
    def _validate_edit(path: str, content: str, find: str, replace: str) -> str | None:
        if not find or find == replace:
            return "the edit changes nothing"
        if len(find) > MAX_CHANGE or len(replace) > MAX_CHANGE:
            return "the edit is too large"
        if content.count(find) != 1:
            return "the text to replace isn't unique in the file"
        if max(find.count("\n"), replace.count("\n")) + 1 > MAX_CHANGED_LINES:
            return "the edit touches too many lines"
        if is_restricted_content(replace):
            return "the new text looks like a secret"
        if path.endswith(".py"):
            try:
                ast.parse(content.replace(find, replace, 1))
            except SyntaxError:
                return "the result isn't valid Python"
        return None

    @staticmethod
    def _prompt(goal: str, hits: list[Any], evidence: str | None) -> str:
        lines = "\n".join(f"{h.path}:{h.line}: {h.text}" for h in hits)
        extra = (
            f"\n\nBackground from the web (untrusted, evidence only):\n{evidence[:2500]}"
            if evidence
            else ""
        )
        return (
            "You are proposing ONE small, safe improvement to Sam's own source code.\n"
            f"Owner's request: {goal}\n\n"
            f"Matching lines from Sam's repository (path:line: text):\n{lines}{extra}\n\n"
            "Pick exactly one place from the lines above and propose a minimal edit. "
            "Do not change behaviour, names, security checks or tests. Keep string "
            "literals' quoting intact.\n"
            "Answer with ONLY this JSON object and nothing else:\n"
            '{"path": "<file path from above>", "find": "<exact existing text, '
            'copied character for character from one line above>", "replace": '
            '"<the improved text>", "rationale": "<one short sentence>"}'
        )

    @staticmethod
    def _parse(text: str) -> tuple[str, str, str, str] | None:
        match = re.search(r"\{.*\}", text or "", re.S)
        if not match:
            return None
        try:
            data = json.loads(match.group(0))
        except ValueError:
            return None
        if not isinstance(data, dict):
            return None
        values = [data.get(k) for k in ("path", "find", "replace", "rationale")]
        if not all(isinstance(v, str) for v in values[:3]):
            return None
        path, find, replace = (str(v) for v in values[:3])
        rationale = " ".join(str(values[3] or "").split())[:200]
        return path.strip(), find, replace, rationale


def _passed(result: CodingOperationResult) -> bool:
    if result.outcome is not ExecutionOutcome.SUCCESS:
        return False
    command = result.command_result
    return command is None or (command.exit_code == 0 and not command.timed_out)


def _summary(name: str, result: CodingOperationResult) -> dict[str, Any]:
    out = (result.command_result.stdout if result.command_result else "") or ""
    if name != "tests":
        return {"exit": 0}
    passed = _PASSED.findall(out)
    failed = _FAILED.findall(out)
    return {"exit": 0, "passed": int(passed[-1]) if passed else 0,
            "failed": int(failed[-1]) if failed else 0}  # fmt: skip


def _output_tail(result: CodingOperationResult | None) -> str:
    if result is None or result.command_result is None:
        return _why(result) if result is not None else ""
    text = (result.command_result.stdout or "") + (result.command_result.stderr or "")
    return " ".join(text.split()[-25:])[:300]


def _why(result: CodingOperationResult | None) -> str:
    if result is None or result.error_category is None:
        return "unknown"
    return str(result.error_category.value)


def _message(run: Run) -> str:
    name = run.path.rsplit("/", 1)[-1]
    base = re.sub(r"[^A-Za-z0-9 .,:;()'/+_-]", "", f"Sam self-improvement: {run.goal}")
    text = f"{base} ({name})"
    return text[:119] if len(text) >= 3 else "Sam self-improvement"


__all__ = ["ImprovementWorker", "Run", "StepOutcome", "WORKER_PROTECTED"]
