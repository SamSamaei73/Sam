"""SelfImprovementEngine: traceable, gated improvement of Sam itself.

OBSERVE -> PROPOSAL -> INVESTIGATE -> IMPLEMENT (development branch) -> TEST
-> SECURITY REGRESSION -> BUILD -> VERIFY -> CHECKPOINT

The engine records and GATES; it executes nothing itself. Implementation
happens through Sam's bounded Coding Agent / the owner's development
workflow, and every step must hand back evidence before the next one opens:

* no skipping steps; IMPLEMENT never on main/master;
* TEST and SECURITY REGRESSION must report zero failures;
* BUILD must exit 0; CHECKPOINT needs a commit on the development branch;
* a change touching a security-critical module (PermissionEngine, credential
  and secret boundaries, HIGH/CRITICAL policy, audit integrity, voice
  identity, Tauri capabilities) stops at NEEDS_SECURITY_REVIEW until the
  owner reviews it. Outcomes never modify security policy.

Engineering Lessons live in their own table, separate from personal Memory.
"""

from __future__ import annotations

import json
import re
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sam.storage.database import Database

ORDER = (
    "observed",
    "proposed",
    "investigating",
    "implementing",
    "testing",
    "security_regression",
    "building",
    "verifying",
    "checkpointed",
)
SIGNALS = {
    # signal kind -> occurrences before a proposal opens
    "owner_request": 1,
    "owner_correction": 1,
    "integration_failure": 2,
    "tool_failure": 3,
    "manual_workaround": 3,
    "slow_workflow": 3,
    "low_confidence": 3,
}
PROTECTED = (
    "src/sam/permissions/",
    "src/sam/memory/sanitization.py",
    "src/sam/lifememory/policy.py",
    "src/sam/storage/audit.py",
    "src/sam/voice_identity/",
    "src/sam/cdi/registry.py",
    "src/sam/apps/access.py",
    "src/sam/models/credentials",
    "src/sam/system/keychain",
    "src/sam/improvement/engine.py",
    "desktop/src-tauri/capabilities/",
    "desktop/src-tauri/src/backend.rs",
)
_BRANCH = re.compile(r"^(?!main$|master$|release)[\w./-]{3,100}$")
_COMMIT = re.compile(r"^[0-9a-f]{7,40}$")


def _utc() -> datetime:
    return datetime.now(UTC)


class WorkflowError(ValueError):
    """A gate refused a transition (reason code in ``args[0]``)."""


@dataclass(frozen=True)
class Proposal:
    proposal_id: str
    title: str
    area: str
    signal: str
    status: str
    security_critical: bool
    detail: dict[str, Any]
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class Lesson:
    lesson_id: str
    area: str
    issue: str
    root_cause: str
    fix: str
    benchmark: str
    rejected: str
    regression_tests: str
    created_at: datetime


def security_critical(paths: list[str]) -> bool:
    return any(path.lstrip("./").startswith(PROTECTED) for path in paths)


class SelfImprovementEngine:
    def __init__(self, db: Database, *, clock: Callable[[], datetime] = _utc) -> None:
        self._db = db
        self._clock = clock

    # ------------------------------------------------------------ signals
    def record_signal(
        self, kind: str, area: str, key: str, title: str
    ) -> Proposal | None:
        """Count one friction signal; open a proposal once it repeats enough."""

        if kind not in SIGNALS:
            raise WorkflowError("unknown_signal")
        now = self._clock().isoformat()
        signal_key = f"{kind}:{area}:{key}"[:160]
        self._db.execute(
            "INSERT INTO improvement_signals (signal_key, count, first_at, last_at) VALUES (?,1,?,?) "
            "ON CONFLICT(signal_key) DO UPDATE SET count = count + 1, last_at = excluded.last_at",
            (signal_key, now, now),
        )
        count = int(
            self._db.query(
                "SELECT count FROM improvement_signals WHERE signal_key = ?",
                (signal_key,),
            )[0][0]
        )
        if count < SIGNALS[kind]:
            return None
        open_ = [
            p
            for p in self.proposals()
            if p.detail.get("signal_key") == signal_key
            and p.status not in ("checkpointed", "rejected")
        ]
        if open_:
            return open_[0]
        return self.propose(
            title, area, kind, {"signal_key": signal_key, "occurrences": count}
        )

    # ----------------------------------------------------------- workflow
    def propose(
        self, title: str, area: str, signal: str, detail: dict[str, Any] | None = None
    ) -> Proposal:
        title = " ".join(title.split())[:200]
        if len(title) < 3:
            raise WorkflowError("title_required")
        now = self._clock()
        detail = dict(detail or {})
        detail["related_lessons"] = [
            lesson.lesson_id for lesson in self.related_lessons(title, area)
        ]
        detail["history"] = [
            {"status": "observed", "at": now.isoformat()},
            {"status": "proposed", "at": now.isoformat()},
        ]
        proposal = Proposal(
            "imp-" + secrets.token_hex(6),
            title,
            area[:80],
            signal[:40],
            "proposed",
            False,
            detail,
            now,
            now,
        )
        self._save(proposal)
        return proposal

    def advance(
        self, proposal_id: str, evidence: dict[str, Any] | None = None
    ) -> Proposal:
        proposal = self.get(proposal_id)
        if proposal is None:
            raise WorkflowError("not_found")
        if proposal.status in ("checkpointed", "rejected"):
            raise WorkflowError("closed")
        evidence = dict(evidence or {})
        current = (
            "verifying"
            if proposal.status == "needs_security_review"
            else proposal.status
        )
        target = ORDER[ORDER.index(current) + 1]
        detail = dict(proposal.detail)
        critical = proposal.security_critical
        if target == "implementing":
            branch = str(evidence.get("branch", ""))
            if not _BRANCH.match(branch):
                raise WorkflowError("development_branch_required")
            paths = [str(p) for p in evidence.get("paths", [])]
            if not paths:
                raise WorkflowError("changed_paths_required")
            critical = security_critical(paths)
            detail.update(branch=branch, paths=paths)
        elif target == "security_regression":
            tests = evidence.get("tests") or {}
            if int(tests.get("failed", 1)) != 0 or int(tests.get("passed", 0)) <= 0:
                raise WorkflowError("tests_must_pass")
            detail["tests"] = tests
        elif target == "building":
            security = evidence.get("security") or {}
            if (
                int(security.get("failed", 1)) != 0
                or int(security.get("passed", 0)) <= 0
            ):
                raise WorkflowError("security_regression_must_pass")
            detail["security"] = security
        elif target == "verifying":
            if int(evidence.get("build_exit", 1)) != 0:
                raise WorkflowError("build_must_succeed")
            detail["build"] = {"exit": 0}
        elif target == "checkpointed":
            if evidence.get("verified") is not True:
                raise WorkflowError("verification_required")
            commit = str(evidence.get("commit", ""))
            if not _COMMIT.match(commit):
                raise WorkflowError("commit_required")
            if critical and detail.get("owner_security_review") is not True:
                self._save(
                    self._with(
                        proposal,
                        status="needs_security_review",
                        detail=detail,
                        critical=critical,
                    )
                )
                raise WorkflowError("needs_security_review")
            detail.update(commit=commit, verified=True)
        elif target == "investigating":
            detail["investigation"] = str(evidence.get("notes", ""))[:2000]
        elif target == "testing":
            detail["implementation"] = str(evidence.get("summary", ""))[:2000]
        detail.setdefault("history", []).append(
            {"status": target, "at": self._clock().isoformat()}
        )
        updated = self._with(proposal, status=target, detail=detail, critical=critical)
        self._save(updated)
        return updated

    def owner_security_review(self, proposal_id: str, approved: bool) -> Proposal:
        """The owner's review of a security-critical change (owner UI only)."""

        proposal = self.get(proposal_id)
        if proposal is None:
            raise WorkflowError("not_found")
        detail = dict(proposal.detail)
        detail["owner_security_review"] = bool(approved)
        status = proposal.status if approved else "rejected"
        updated = self._with(
            proposal, status=status, detail=detail, critical=proposal.security_critical
        )
        self._save(updated)
        return updated

    def reject(self, proposal_id: str, reason: str) -> Proposal:
        proposal = self.get(proposal_id)
        if proposal is None:
            raise WorkflowError("not_found")
        detail = dict(proposal.detail)
        detail["rejected_reason"] = reason[:400]
        updated = self._with(
            proposal,
            status="rejected",
            detail=detail,
            critical=proposal.security_critical,
        )
        self._save(updated)
        return updated

    # ------------------------------------------------------------ storage
    def get(self, proposal_id: str) -> Proposal | None:
        rows = self._db.query(
            "SELECT proposal_id, title, area, signal, status, security_critical, detail, created_at, "
            "updated_at FROM improvement_proposals WHERE proposal_id = ?",
            (proposal_id,),
        )
        return self._row(rows[0]) if rows else None

    def proposals(self, limit: int = 50) -> list[Proposal]:
        rows = self._db.query(
            "SELECT proposal_id, title, area, signal, status, security_critical, detail, created_at, "
            "updated_at FROM improvement_proposals ORDER BY updated_at DESC LIMIT ?",
            (limit,),
        )
        return [self._row(r) for r in rows]

    def _with(
        self, proposal: Proposal, *, status: str, detail: dict[str, Any], critical: bool
    ) -> Proposal:
        return Proposal(
            proposal.proposal_id,
            proposal.title,
            proposal.area,
            proposal.signal,
            status,
            critical,
            detail,
            proposal.created_at,
            self._clock(),
        )

    def _save(self, p: Proposal) -> None:
        body = json.dumps(p.detail, ensure_ascii=False)[:20000]
        self._db.execute(
            "INSERT OR REPLACE INTO improvement_proposals (proposal_id, title, area, signal, status, "
            "security_critical, detail, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (
                p.proposal_id,
                p.title,
                p.area,
                p.signal,
                p.status,
                int(p.security_critical),
                body,
                p.created_at.isoformat(),
                p.updated_at.isoformat(),
            ),
        )

    @staticmethod
    def _row(r: tuple[Any, ...]) -> Proposal:
        return Proposal(
            r[0],
            r[1],
            r[2],
            r[3],
            r[4],
            bool(r[5]),
            json.loads(r[6]),
            datetime.fromisoformat(r[7]),
            datetime.fromisoformat(r[8]),
        )

    # ------------------------------------------------- engineering lessons
    def add_lesson(
        self,
        area: str,
        issue: str,
        root_cause: str,
        fix: str,
        *,
        benchmark: str = "",
        rejected: str = "",
        regression_tests: str = "",
        lesson_id: str | None = None,
    ) -> Lesson:
        now = self._clock()
        lesson = Lesson(
            lesson_id or "les-" + secrets.token_hex(6),
            area[:80],
            issue[:600],
            root_cause[:800],
            fix[:800],
            benchmark[:400],
            rejected[:600],
            regression_tests[:400],
            now,
        )
        self._db.execute(
            "INSERT OR IGNORE INTO engineering_lessons (lesson_id, area, issue, root_cause, fix, benchmark, "
            "rejected, regression_tests, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (
                lesson.lesson_id,
                lesson.area,
                lesson.issue,
                lesson.root_cause,
                lesson.fix,
                lesson.benchmark,
                lesson.rejected,
                lesson.regression_tests,
                now.isoformat(),
                now.isoformat(),
            ),
        )
        return lesson

    def lessons(self, limit: int = 100) -> list[Lesson]:
        rows = self._db.query(
            "SELECT lesson_id, area, issue, root_cause, fix, benchmark, rejected, regression_tests, "
            "created_at FROM engineering_lessons ORDER BY created_at DESC LIMIT ?",
            (limit,),
        )
        return [
            Lesson(
                r[0],
                r[1],
                r[2],
                r[3],
                r[4],
                r[5],
                r[6],
                r[7],
                datetime.fromisoformat(r[8]),
            )
            for r in rows
        ]

    def related_lessons(self, text: str, area: str = "") -> list[Lesson]:
        """Earlier lessons for the same problem, so it is not solved twice."""

        words = {w for w in re.findall(r"[a-z0-9]{4,}", text.lower())}
        found: list[tuple[int, Lesson]] = []
        for lesson in self.lessons(500):
            hay = (
                f"{lesson.area} {lesson.issue} {lesson.root_cause} {lesson.fix}".lower()
            )
            score = sum(1 for w in words if w in hay) + (
                2 if area and lesson.area == area else 0
            )
            if score >= 2:
                found.append((score, lesson))
        found.sort(key=lambda x: x[0], reverse=True)
        return [lesson for _, lesson in found[:5]]


# Real lessons from Sam's own development (engineering knowledge, no personal data).
SEED_LESSONS: tuple[dict[str, str], ...] = (
    {
        "lesson_id": "les-bridge-post-body",
        "area": "desktop-bridge",
        "issue": "A desktop view stayed on 'Loading…' although the backend route answered in 13 ms.",
        "root_cause": "The Tauri command sent no JSON body to a POST route; the bridge refuses a body-less POST.",
        "fix": "Send an empty JSON object; the view now shows load errors with a retry.",
        "regression_tests": "config_tests::post_routes_are_never_called_without_a_body; create.test.tsx error test",
    },
    {
        "lesson_id": "les-adhoc-tcc-reset",
        "area": "macos-signing",
        "issue": "macOS Accessibility/Screen Recording grants disappear after every rebuild.",
        "root_cause": "Ad-hoc signatures make the designated requirement a cdhash, which changes per build.",
        "fix": "sign-dev.sh signs with a stable local identity when present (certificate leaf requirement).",
        "rejected": "Disabling SIP/TCC or resetting the TCC database: weakens security; not acceptable.",
        "regression_tests": "sign-dev.sh verify --strict; docs/signing.md",
    },
    {
        "lesson_id": "les-verify-not-exit-code",
        "area": "cdi",
        "issue": "'Opened in Preview' was reported although Preview showed no window.",
        "root_cause": "Success was inferred from the launcher's exit code.",
        "fix": "Verify the effect (a focused window via Accessibility); otherwise report honestly.",
        "regression_tests": "test_open_in_preview_is_verified_not_assumed",
    },
    {
        "lesson_id": "les-persian-zwnj",
        "area": "language",
        "issue": "Persian phrases such as 'ترجیح می‌دم' did not match text patterns.",
        "root_cause": "Persian joins word parts with ZWNJ (U+200C) as well as spaces.",
        "fix": "Patterns accept whitespace or ZWNJ between Persian word parts.",
        "regression_tests": "tests/test_lifememory.py Persian extraction tests",
    },
    {
        "lesson_id": "les-open-is-not-control",
        "area": "cdi",
        "issue": "Sam opened Spotify for 'play music' but could not operate it, and said 'Opened' as if the task were done.",
        "root_cause": "Opening an app was treated as completing the task; success came from exit codes, not from the app's state.",
        "fix": "Multi-step tasks run to the end (search, press Play) and success is verified: player state for playback, window change for clicks, field text for typing, a running app for opens.",
        "regression_tests": "tests/test_device_agent.py",
    },
    {
        "lesson_id": "les-new-chat-is-not-new-sam",
        "area": "continuity",
        "issue": "After sleep, restart or New Chat, Sam acted as if nothing had been discussed.",
        "root_cause": "Text chat sent only the current message; the transcript lived only in the window and voice context was erased on sleep.",
        "fix": "Threads persist locally; each turn gets its thread's recent turns plus checkpoints of recent conversations and owner Memory in one bounded block.",
        "regression_tests": "tests/test_continuity.py",
    },
)


def seed_lessons(engine: SelfImprovementEngine) -> None:
    for lesson in SEED_LESSONS:
        engine.add_lesson(**lesson)


__all__ = [
    "ORDER",
    "PROTECTED",
    "SEED_LESSONS",
    "SIGNALS",
    "Lesson",
    "Proposal",
    "SelfImprovementEngine",
    "WorkflowError",
    "security_critical",
    "seed_lessons",
]
