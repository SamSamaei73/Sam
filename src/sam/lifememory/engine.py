"""LifeMemoryEngine: the trusted gate between conversations and memory.

observe():  owner message -> extract -> policy -> dedup/update/supersede ->
            store + provenance (+ relationship/project links)
retrieve(): query -> domain/scope cues -> rank (relevance, scope,
            importance, recency, confidence, pin) -> a SMALL result
consolidate(): merge duplicates, supersede, promote repeated patterns,
            expire temporary context, decay stale low-value items; pinned
            and explicit memories are preserved, provenance retained.

Owner operations (edit/delete/pin/scope/outdated/manual add) are explicit
calls from the owner's own UI or commands; a model can never call them.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Iterable
from datetime import UTC, datetime, timedelta

from sam.lifememory import extract as ex
from sam.lifememory.models import (
    GLOBAL,
    IMPORTANCE_WEIGHT,
    PROMOTE_AFTER,
    Candidate,
    ConsolidationReport,
    Domain,
    Importance,
    Kind,
    Layer,
    LifeMemory,
    ObserveReport,
    Scored,
    Source,
    Status,
    Temporal,
    norm,
    tokens,
)
from sam.lifememory.policy import decide, secret_like
from sam.lifememory.store import LifeMemoryStore, new_id

Clock = Callable[[], datetime]

_RECALL_CUE = re.compile(
    r"\b(?:i\s+told\s+you|i\s+said|i\s+mentioned|about\s+me|myself|my\s+life|happened|personal)\b"
    r"|گفته\s*بودم|بهت\s*گفتم",
    re.IGNORECASE,
)
_FEEL_CUE = re.compile(
    r"\b(?:feel|felt|feeling|concern(?:ed)?|worr(?:y|ied)|nervous|anxious|stress(?:ed)?|scared|"
    r"upset|frustrat\w*)\b|نگران|استرس|احساس",
    re.IGNORECASE,
)
_PEOPLE_CUE = re.compile(
    r"\b(?:who|friend|family|wife|husband|partner|brother|sister|mother|father|colleague|"
    r"helping|helped)\b|دوستم|کی\s*بود",
    re.IGNORECASE,
)
_EVENT_CUE = re.compile(
    r"\b(?:presentation|interview|exam|trip|wedding|birthday|event|happened|milestone)\b",
    re.I,
)
_PREF_CUE = re.compile(
    r"\b(?:prefer|preference|like|style|voice|language|concise|format)\b|ترجیح", re.I
)
_DECISION_CUE = re.compile(
    r"\b(?:decid|decision|chose|chosen|architecture|why\s+did\s+we)\w*", re.I
)
_GOAL_CUE = re.compile(
    r"\b(?:goal|plan|aim|want\s+to|career|job|role|interview)\w*", re.I
)

_LAYER = {
    Domain.PREFERENCE: Layer.SEMANTIC,
    Domain.WORK: Layer.SEMANTIC,
    Domain.GOAL: Layer.SEMANTIC,
    Domain.ROUTINE: Layer.SEMANTIC,
    Domain.LIFE_EVENT: Layer.EPISODIC,
    Domain.REFLECTION: Layer.PERSONAL,
    Domain.PERSONAL_CONTEXT: Layer.PERSONAL,
    Domain.RELATIONSHIP: Layer.PERSONAL,
    Domain.PROJECT: Layer.PROJECT,
    Domain.DECISION: Layer.PROJECT,
}


def _utc() -> datetime:
    return datetime.now(UTC)


class LifeMemoryEngine:
    def __init__(
        self,
        store: LifeMemoryStore,
        *,
        reflection_enabled: Callable[[], bool] = lambda: False,
        clock: Clock = _utc,
    ) -> None:
        self.store = store
        self._reflection = reflection_enabled
        self._clock = clock
        self._observed = 0

    # ============================================================ observe
    def observe(
        self,
        message: str,
        *,
        conversation_ref: str | None = None,
        project_hint: str | None = None,
        temporary: bool = False,
    ) -> ObserveReport:
        if temporary:
            return ObserveReport(skipped="temporary_conversation")
        candidates = ex.extract(message, project_hint=project_hint)
        if not candidates:
            return ObserveReport()
        stored: list[str] = []
        updated: list[str] = []
        superseded: list[str] = []
        rejected: list[str] = []
        pending: list[str] = []
        now = self._clock()
        with self.store.transaction():
            for candidate in candidates:
                reason = decide(candidate, reflection_enabled=self._reflection())
                if reason is not None:
                    rejected.append(reason)
                    continue
                memory, was_new, replaced = self._upsert(
                    candidate, now, conversation_ref, message
                )
                if memory.status is Status.CANDIDATE:
                    pending.append(memory.memory_id)
                elif was_new:
                    stored.append(memory.memory_id)
                else:
                    updated.append(memory.memory_id)
                superseded.extend(replaced)
                self._link(memory, candidate)
        self._observed += 1
        if self._observed % 25 == 0:
            self.consolidate()
        return ObserveReport(
            tuple(stored),
            tuple(updated),
            tuple(superseded),
            tuple(rejected),
            tuple(pending),
        )

    def _match(self, candidate: Candidate) -> LifeMemory | None:
        target = norm(candidate.content)
        for memory in self.store.all(include_archived=False):
            if memory.domain is candidate.domain and memory.scope == candidate.scope:
                if norm(memory.content) == target:
                    return memory
                if (
                    candidate.kind is Kind.OBSERVED_PATTERN
                    and memory.kind is Kind.OBSERVED_PATTERN
                    and memory.subject == candidate.subject
                    and memory.temporal is not Temporal.SUPERSEDED
                ):
                    return memory
        return None

    def _upsert(
        self, candidate: Candidate, now: datetime, ref: str | None, message: str
    ) -> tuple[LifeMemory, bool, list[str]]:
        source = Source.OWNER_EXPLICIT if candidate.explicit else Source.CONVERSATION
        excerpt = message.strip()[:240]
        existing = self._match(candidate)
        if existing is not None:
            count = existing.evidence_count + 1
            status = existing.status
            confidence = max(existing.confidence, candidate.confidence)
            if existing.kind is Kind.OBSERVED_PATTERN:
                confidence = min(0.95, 0.4 + 0.15 * (count - 1))
                if count >= PROMOTE_AFTER and status is Status.CANDIDATE:
                    status = Status.ACTIVE
            importance = (
                Importance.HIGH
                if Importance.HIGH in (existing.importance, candidate.importance)
                else existing.importance
            )
            valid_until = existing.valid_until
            if candidate.valid_days is not None:
                valid_until = max(
                    valid_until or now, now + timedelta(days=candidate.valid_days)
                )
            memory = _copy(
                existing,
                evidence_count=count,
                confidence=confidence,
                status=status,
                importance=importance,
                last_seen_at=now,
                updated_at=now,
                valid_until=valid_until,
                source=Source.OWNER_EXPLICIT if candidate.explicit else existing.source,
                temporal=Temporal.CURRENT
                if existing.temporal is Temporal.HISTORICAL
                and candidate.temporal is Temporal.CURRENT
                else existing.temporal,
            )
            self.store.put(memory)
            self.store.add_evidence(memory.memory_id, now, source.value, ref, excerpt)
            return (
                memory,
                False,
                self._supersede(memory, now) if status is Status.ACTIVE else [],
            )
        status = (
            Status.CANDIDATE
            if candidate.kind is Kind.OBSERVED_PATTERN
            else Status.ACTIVE
        )
        memory = LifeMemory(
            memory_id=new_id(),
            domain=candidate.domain,
            kind=candidate.kind,
            layer=Layer.PROJECT
            if candidate.scope != GLOBAL
            and candidate.domain in (Domain.PROJECT, Domain.DECISION, Domain.PREFERENCE)
            else _LAYER[candidate.domain],
            content=candidate.content,
            subject=candidate.subject,
            scope=candidate.scope,
            temporal=candidate.temporal,
            importance=candidate.importance,
            confidence=candidate.confidence,
            evidence_count=1,
            pinned=False,
            status=status,
            sensitive=candidate.sensitive,
            source=source,
            created_at=now,
            updated_at=now,
            last_seen_at=now,
            valid_until=now + timedelta(days=candidate.valid_days)
            if candidate.valid_days
            else None,
        )
        self.store.put(memory)
        self.store.add_evidence(memory.memory_id, now, source.value, ref, excerpt)
        replaced = self._supersede(memory, now) if status is Status.ACTIVE else []
        return memory, True, replaced

    def _supersede(self, memory: LifeMemory, now: datetime) -> list[str]:
        """A newer CURRENT memory about the same subject makes older ones
        SUPERSEDED (kept, visible under Archived/Superseded, never injected)."""

        if not memory.subject:
            return []
        replaced: list[str] = []
        for other in self.store.by_subject(memory.subject):
            if (
                other.memory_id != memory.memory_id
                and other.scope == memory.scope
                and other.temporal is not Temporal.SUPERSEDED
                and other.created_at <= memory.last_seen_at
                and other.last_seen_at <= memory.last_seen_at
                and norm(other.content) != norm(memory.content)
            ):
                self.store.put(
                    _copy(
                        other,
                        temporal=Temporal.SUPERSEDED,
                        superseded_by=memory.memory_id,
                        updated_at=now,
                    )
                )
                replaced.append(other.memory_id)
        return replaced

    def _link(self, memory: LifeMemory, candidate: Candidate) -> None:
        """Lightweight graph in SQLite: person -> project, memory -> project."""

        if candidate.project is None:
            return
        anchor = self._project_anchor(candidate.project)
        if anchor is not None and anchor.memory_id != memory.memory_id:
            relation = (
                "helps_with"
                if memory.domain is Domain.RELATIONSHIP
                else "about_project"
            )
            self.store.link(memory.memory_id, relation, anchor.memory_id)

    def _project_anchor(self, project: str) -> LifeMemory | None:
        scope = f"project:{project}"
        for memory in self.store.all(include_archived=False):
            if (
                memory.domain is Domain.PROJECT
                and memory.scope == scope
                and memory.subject == scope
            ):
                return memory
        now = self._clock()
        anchor = LifeMemory(
            memory_id=new_id(),
            domain=Domain.PROJECT,
            kind=Kind.OWNER_STATED_FACT,
            layer=Layer.PROJECT,
            content=f"Project: {project.replace('-', ' ').title()}.",
            subject=scope,
            scope=scope,
            temporal=Temporal.CURRENT,
            importance=Importance.MEDIUM,
            confidence=0.9,
            evidence_count=1,
            pinned=False,
            status=Status.ACTIVE,
            sensitive=False,
            source=Source.CONVERSATION,
            created_at=now,
            updated_at=now,
            last_seen_at=now,
        )
        self.store.put(anchor)
        return anchor

    # =========================================================== retrieve
    def retrieve(
        self,
        query: str,
        *,
        project: str | None = None,
        limit: int = 8,
        domains: Iterable[Domain] | None = None,
        include_sensitive: bool = True,
    ) -> list[Scored]:
        now = self._clock()
        q = tokens(query)
        allowed = set(domains) if domains is not None else None
        project = project or ex.project_of(query)
        scope = f"project:{project}" if project else None
        cues = self._cues(query)
        out: list[Scored] = []
        for memory in self.store.all(include_archived=False):
            if not memory.usable(now):
                continue
            if allowed is not None and memory.domain not in allowed:
                continue
            if memory.sensitive and not include_sensitive:
                continue
            if memory.scope != GLOBAL and memory.scope != scope:
                # Another project's context never leaks into this one.
                continue
            m = tokens(memory.content + " " + (memory.subject or "").replace(":", " "))
            overlap = len(q & m)
            relevance = (
                overlap / math.sqrt(max(1, len(q)) * max(1, len(m))) if q and m else 0.0
            )
            if scope is not None and memory.scope == scope:
                relevance = max(relevance, 0.35)
            if memory.domain in cues:
                relevance += (
                    0.25 if overlap or memory.domain is not Domain.PREFERENCE else 0.1
                )
            if relevance <= 0.0:
                continue
            out.append(
                Scored(memory, self._score(memory, relevance, scope, now), relevance)
            )
        out.sort(key=lambda s: s.score, reverse=True)
        return out[:limit]

    def _cues(self, query: str) -> set[Domain]:
        cues: set[Domain] = set()
        if _RECALL_CUE.search(query):
            cues |= {Domain.LIFE_EVENT, Domain.PERSONAL_CONTEXT, Domain.RELATIONSHIP}
        if _FEEL_CUE.search(query):
            cues.add(Domain.REFLECTION)
        if _PEOPLE_CUE.search(query):
            cues.add(Domain.RELATIONSHIP)
        if _EVENT_CUE.search(query):
            cues |= {Domain.LIFE_EVENT, Domain.REFLECTION}
        if _PREF_CUE.search(query):
            cues.add(Domain.PREFERENCE)
        if _DECISION_CUE.search(query):
            cues.add(Domain.DECISION)
        if _GOAL_CUE.search(query) or ex.career_related(query):
            cues |= {Domain.GOAL, Domain.WORK}
        return cues

    @staticmethod
    def _score(
        memory: LifeMemory, relevance: float, scope: str | None, now: datetime
    ) -> float:
        age_days = max(0.0, (now - memory.last_seen_at).total_seconds() / 86400)
        recency = math.exp(-age_days / 120)
        temporal = {
            Temporal.CURRENT: 1.0,
            Temporal.TEMPORARY: 0.9
            if (memory.valid_until is None or memory.valid_until > now)
            else 0.3,
            Temporal.HISTORICAL: 0.35,
            Temporal.SUPERSEDED: 0.0,
        }[memory.temporal]
        explicit = (
            1.0 if (memory.pinned or memory.source is Source.OWNER_EXPLICIT) else 0.0
        )
        scope_match = 1.0 if (scope is not None and memory.scope == scope) else 0.0
        score = (
            0.45 * min(1.0, relevance)
            + 0.15 * IMPORTANCE_WEIGHT[memory.importance]
            + 0.10 * memory.confidence
            + 0.10 * recency
            + 0.10 * scope_match
            + 0.10 * explicit
        ) * temporal
        return round(min(1.0, score), 4)

    def standing_preferences(
        self, project: str | None, limit: int = 6
    ) -> list[LifeMemory]:
        """Confirmed style/workflow preferences that apply to every turn (in
        scope). Observed patterns appear here only after PROMOTE_AFTER."""

        now = self._clock()
        scope = f"project:{project}" if project else None
        found = [
            m
            for m in self.store.all(include_archived=False)
            if m.usable(now)
            and m.domain is Domain.PREFERENCE
            and m.temporal is Temporal.CURRENT
            and (m.scope == GLOBAL or m.scope == scope)
            and (
                (m.subject or "").startswith(("style:", "workflow:"))
                or m.source is Source.OWNER_EXPLICIT
                or m.pinned
            )
            and (
                m.kind is not Kind.OBSERVED_PATTERN or m.evidence_count >= PROMOTE_AFTER
            )
        ]
        found.sort(
            key=lambda m: (m.pinned, IMPORTANCE_WEIGHT[m.importance], m.last_seen_at),
            reverse=True,
        )
        return found[:limit]

    # ============================================== owner control (trusted)
    def add_manual(
        self, content: str, domain: Domain, scope: str = GLOBAL
    ) -> LifeMemory:
        content = " ".join(content.split())
        if secret_like(content):
            raise ValueError("secret_like_content")
        if not 3 <= len(content) <= 1000:
            raise ValueError("content_length")
        now = self._clock()
        memory = LifeMemory(
            memory_id=new_id(),
            domain=domain,
            kind=Kind.MANUAL_OWNER_ENTRY,
            layer=Layer.PROJECT if scope != GLOBAL else _LAYER[domain],
            content=content,
            subject=ex.subject_of(
                content,
                domain,
                scope.removeprefix("project:") if scope != GLOBAL else None,
            ),
            scope=scope,
            temporal=Temporal.CURRENT,
            importance=Importance.HIGH,
            confidence=1.0,
            evidence_count=1,
            pinned=False,
            status=Status.ACTIVE,
            sensitive=domain in (Domain.REFLECTION,),
            source=Source.MANUAL_EDIT,
            created_at=now,
            updated_at=now,
            last_seen_at=now,
        )
        with self.store.transaction():
            self.store.put(memory)
            self.store.add_evidence(
                memory.memory_id, now, Source.MANUAL_EDIT.value, None, None
            )
            self._supersede(memory, now)
        return memory

    def edit(self, memory_id: str, content: str) -> LifeMemory | None:
        """Owner correction: the owner's words replace the content; the kind
        becomes MANUAL_OWNER_ENTRY (it is no longer an inference)."""

        memory = self.store.get(memory_id)
        content = " ".join(content.split())
        if memory is None:
            return None
        if secret_like(content) or not 3 <= len(content) <= 1000:
            raise ValueError("content_rejected")
        now = self._clock()
        updated = _copy(
            memory,
            content=content,
            kind=Kind.MANUAL_OWNER_ENTRY,
            confidence=1.0,
            status=Status.ACTIVE,
            source=Source.MANUAL_EDIT,
            updated_at=now,
            last_seen_at=now,
        )
        with self.store.transaction():
            self.store.put(updated)
            self.store.add_evidence(memory_id, now, "manual_edit", None, None)
        return updated

    def set_pinned(self, memory_id: str, pinned: bool) -> LifeMemory | None:
        return self._update(memory_id, pinned=pinned)

    def mark_outdated(self, memory_id: str) -> LifeMemory | None:
        return self._update(memory_id, temporal=Temporal.HISTORICAL, pinned=False)

    def restore(self, memory_id: str) -> LifeMemory | None:
        return self._update(
            memory_id,
            temporal=Temporal.CURRENT,
            status=Status.ACTIVE,
            superseded_by=None,
        )

    def set_scope(self, memory_id: str, scope: str) -> LifeMemory | None:
        if scope != GLOBAL and not re.fullmatch(r"project:[\w-]{1,60}", scope):
            raise ValueError("invalid_scope")
        return self._update(memory_id, scope=scope)

    def set_domain(self, memory_id: str, domain: Domain) -> LifeMemory | None:
        return self._update(memory_id, domain=domain, layer=_LAYER[domain])

    def delete(self, memory_id: str) -> bool:
        return self.store.delete(memory_id)

    def forget_matching(self, text: str) -> list[LifeMemory]:
        """'Forget that …': the single clearly-best match, or the ambiguous
        set (nothing deleted) so the caller can ask which one."""

        hits = self.retrieve(text, limit=3)
        if not hits:
            return []
        if len(hits) == 1 or hits[0].relevance >= hits[1].relevance + 0.15:
            self.store.delete(hits[0].memory.memory_id)
            return [hits[0].memory]
        return [h.memory for h in hits]

    def _update(self, memory_id: str, **changes: object) -> LifeMemory | None:
        memory = self.store.get(memory_id)
        if memory is None:
            return None
        updated = _copy(memory, updated_at=self._clock(), **changes)
        self.store.put(updated)
        return updated

    # ========================================================= consolidate
    def consolidate(self) -> ConsolidationReport:
        report = ConsolidationReport()
        now = self._clock()
        with self.store.transaction():
            memories = self.store.all()
            # 1. merge exact duplicates (same domain, scope, normalised text)
            seen: dict[tuple[str, str, str], LifeMemory] = {}
            for memory in sorted(memories, key=lambda m: m.created_at):
                key = (memory.domain.value, memory.scope, norm(memory.content))
                keep = seen.get(key)
                if keep is None:
                    seen[key] = memory
                    continue
                merged = _copy(
                    keep,
                    evidence_count=keep.evidence_count + memory.evidence_count,
                    pinned=keep.pinned or memory.pinned,
                    importance=max(
                        keep.importance,
                        memory.importance,
                        key=lambda i: IMPORTANCE_WEIGHT[i],
                    ),
                    confidence=max(keep.confidence, memory.confidence),
                    last_seen_at=max(keep.last_seen_at, memory.last_seen_at),
                    updated_at=now,
                )
                self.store.put(merged)
                self.store.move_children(memory.memory_id, keep.memory_id)
                self.store.delete(memory.memory_id)
                seen[key] = merged
                report.merged += 1
            for memory in self.store.all():
                # 2. temporary context past its window becomes historical
                if (
                    memory.temporal is Temporal.TEMPORARY
                    and memory.valid_until is not None
                    and memory.valid_until <= now
                    and not memory.pinned
                ):
                    self.store.put(
                        _copy(
                            memory,
                            temporal=Temporal.HISTORICAL,
                            importance=Importance.LOW,
                            updated_at=now,
                        )
                    )
                    report.expired += 1
                    continue
                # 3. repeated patterns are promoted
                if (
                    memory.status is Status.CANDIDATE
                    and memory.evidence_count >= PROMOTE_AFTER
                ):
                    self.store.put(_copy(memory, status=Status.ACTIVE, updated_at=now))
                    report.promoted += 1
                    continue
                age = (now - memory.last_seen_at).days
                # 4. weak, unrepeated candidates are forgotten
                if memory.status is Status.CANDIDATE and age > 120:
                    self.store.delete(memory.memory_id)
                    report.forgotten_candidates += 1
                    continue
                protected = memory.pinned or memory.source in (
                    Source.OWNER_EXPLICIT,
                    Source.MANUAL_EDIT,
                )
                if protected:
                    continue
                # 5. stale low-value memories fade; medium ones lose priority
                if (
                    memory.importance is Importance.LOW
                    and age > 180
                    and memory.status is Status.ACTIVE
                ):
                    self.store.put(
                        _copy(memory, status=Status.ARCHIVED, updated_at=now)
                    )
                    report.archived += 1
                elif memory.importance is Importance.MEDIUM and age > 365:
                    self.store.put(
                        _copy(memory, importance=Importance.LOW, updated_at=now)
                    )
                    report.demoted += 1
            # 6. supersession across subjects (newest current wins)
            subjects: dict[tuple[str, str], list[LifeMemory]] = {}
            for memory in self.store.all(include_archived=False):
                if (
                    memory.subject
                    and memory.temporal is not Temporal.SUPERSEDED
                    and memory.status is Status.ACTIVE
                ):
                    subjects.setdefault((memory.subject, memory.scope), []).append(
                        memory
                    )
            for group in subjects.values():
                if len(group) > 1 and not (group[0].subject or "").startswith(
                    ("project:", "person:")
                ):
                    group.sort(key=lambda m: m.last_seen_at, reverse=True)
                    for older in group[1:]:
                        self.store.put(
                            _copy(
                                older,
                                temporal=Temporal.SUPERSEDED,
                                superseded_by=group[0].memory_id,
                                updated_at=now,
                            )
                        )
                        report.superseded += 1
        return report

    # ============================================================ summary
    def summary(self) -> dict[str, list[LifeMemory]]:
        """OWNER CONTEXT SUMMARY, derived from memories (not a source of truth)."""

        now = self._clock()
        active = [m for m in self.store.all(include_archived=False) if m.usable(now)]
        active = [
            m
            for m in active
            if m.kind is not Kind.OBSERVED_PATTERN or m.evidence_count >= PROMOTE_AFTER
        ]

        def top(pred: Callable[[LifeMemory], bool], n: int = 6) -> list[LifeMemory]:
            items = [m for m in active if pred(m)]
            items.sort(
                key=lambda m: (
                    m.pinned,
                    IMPORTANCE_WEIGHT[m.importance],
                    m.last_seen_at,
                ),
                reverse=True,
            )
            return items[:n]

        recent = now - timedelta(days=30)
        return {
            "preferences": top(
                lambda m: (
                    m.domain is Domain.PREFERENCE and m.temporal is Temporal.CURRENT
                )
            ),
            "projects": top(
                lambda m: m.domain in (Domain.PROJECT, Domain.DECISION) and not m.anchor
            ),
            "goals": top(lambda m: m.domain is Domain.GOAL),
            "work": top(lambda m: m.domain in (Domain.WORK, Domain.ROUTINE)),
            "personal": top(
                lambda m: (
                    m.domain
                    in (Domain.PERSONAL_CONTEXT, Domain.RELATIONSHIP, Domain.REFLECTION)
                    and m.temporal is not Temporal.HISTORICAL
                )
            ),
            "recent": top(
                lambda m: (
                    m.created_at >= recent
                    and m.importance is not Importance.LOW
                    and m.domain
                    in (
                        Domain.LIFE_EVENT,
                        Domain.DECISION,
                        Domain.GOAL,
                        Domain.PREFERENCE,
                    )
                ),
                5,
            ),
        }

    def why(self, memory_id: str) -> dict[str, object] | None:
        """'Why does Sam know this?': provenance for one memory."""

        memory = self.store.get(memory_id)
        if memory is None:
            return None
        return {
            "memory": memory,
            "evidence": self.store.evidence(memory_id),
            "links": self.store.links(memory_id),
        }


def _copy(memory: LifeMemory, **changes: object) -> LifeMemory:
    from dataclasses import replace

    return replace(memory, **changes)  # type: ignore[arg-type]


__all__ = ["LifeMemoryEngine"]
