"""Closed vocabularies and records for Personal Life Memory.

The values mirror the CHECK constraints of migration V10, so an unknown
domain, kind or time state can be neither constructed here nor written there.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field, replace
from datetime import datetime
from enum import StrEnum


class Domain(StrEnum):
    PREFERENCE = "preference"
    PERSONAL_CONTEXT = "personal_context"
    LIFE_EVENT = "life_event"
    RELATIONSHIP = "relationship"
    GOAL = "goal"
    PROJECT = "project"
    WORK = "work"
    REFLECTION = "reflection"
    ROUTINE = "routine"
    DECISION = "decision"


class Kind(StrEnum):
    """Fact vs inference. An inference is never shown as an owner fact."""

    OWNER_STATED_FACT = "owner_stated_fact"
    OWNER_PREFERENCE = "owner_preference"
    OBSERVED_PATTERN = "observed_pattern"
    SAM_INFERENCE = "sam_inference"
    LIFE_EVENT = "life_event"
    DECISION = "decision"
    MANUAL_OWNER_ENTRY = "manual_owner_entry"


class Layer(StrEnum):
    EPISODIC = "episodic"
    SEMANTIC = "semantic"
    PROJECT = "project"
    PERSONAL = "personal"


class Temporal(StrEnum):
    CURRENT = "current"
    HISTORICAL = "historical"
    TEMPORARY = "temporary"
    SUPERSEDED = "superseded"


class Importance(StrEnum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class Status(StrEnum):
    ACTIVE = "active"
    CANDIDATE = "candidate"  # weak evidence: never injected into a model
    ARCHIVED = "archived"


class Source(StrEnum):
    CONVERSATION = "conversation"
    OWNER_EXPLICIT = "owner_explicit"
    MANUAL_EDIT = "manual_edit"
    PROJECT = "project"
    PROFESSIONAL = "professional"
    CONNECTED_APP = "connected_app"
    OUTCOME = "outcome"
    LEGACY_MEMORY = "legacy_memory"


GLOBAL = "global"
IMPORTANCE_WEIGHT = {Importance.HIGH: 1.0, Importance.MEDIUM: 0.55, Importance.LOW: 0.2}
PROMOTE_AFTER = 3  # repeated signals before an observed pattern is used

KIND_LABEL = {
    Kind.OWNER_STATED_FACT: "You told Sam",
    Kind.OWNER_PREFERENCE: "Your preference",
    Kind.OBSERVED_PATTERN: "Pattern Sam noticed",
    Kind.SAM_INFERENCE: "Sam's inference (not a fact)",
    Kind.LIFE_EVENT: "Life event you shared",
    Kind.DECISION: "Decision",
    Kind.MANUAL_OWNER_ENTRY: "Your entry",
}


@dataclass(frozen=True)
class Candidate:
    """A proposed memory: nothing is stored until the policy and the engine
    have decided. ``explicit`` = the owner asked Sam to remember."""

    domain: Domain
    kind: Kind
    content: str
    importance: Importance
    confidence: float
    subject: str | None = None
    scope: str = GLOBAL
    temporal: Temporal = Temporal.CURRENT
    valid_days: int | None = None
    sensitive: bool = False
    explicit: bool = False
    correction: bool = False
    people: tuple[str, ...] = ()
    project: str | None = None

    def with_(self, **changes: object) -> Candidate:
        return replace(self, **changes)  # type: ignore[arg-type]


@dataclass(frozen=True)
class LifeMemory:
    memory_id: str
    domain: Domain
    kind: Kind
    layer: Layer
    content: str
    subject: str | None
    scope: str
    temporal: Temporal
    importance: Importance
    confidence: float
    evidence_count: int
    pinned: bool
    status: Status
    sensitive: bool
    source: Source
    created_at: datetime
    updated_at: datetime
    last_seen_at: datetime
    valid_until: datetime | None = None
    superseded_by: str | None = None

    @property
    def anchor(self) -> bool:
        """A structural project node (graph anchor), not something to recite."""

        return (
            self.domain is Domain.PROJECT
            and self.subject is not None
            and self.subject == self.scope
        )

    def usable(self, now: datetime) -> bool:
        if self.status is not Status.ACTIVE or self.temporal is Temporal.SUPERSEDED:
            return False
        return True


@dataclass(frozen=True)
class Evidence:
    observed_at: datetime
    source: str
    conversation_ref: str | None
    excerpt: str | None


@dataclass(frozen=True)
class Scored:
    memory: LifeMemory
    score: float
    relevance: float


@dataclass(frozen=True)
class ObserveReport:
    stored: tuple[str, ...] = ()
    updated: tuple[str, ...] = ()
    superseded: tuple[str, ...] = ()
    rejected: tuple[str, ...] = ()  # reason codes only, never content
    candidates: tuple[str, ...] = ()
    skipped: str | None = None


@dataclass
class ConsolidationReport:
    merged: int = 0
    superseded: int = 0
    promoted: int = 0
    expired: int = 0
    archived: int = 0
    forgotten_candidates: int = 0
    demoted: int = 0
    notes: list[str] = field(default_factory=list)


# ------------------------------------------------------------------ text

_ARABIC_TO_PERSIAN = str.maketrans({"ي": "ی", "ك": "ک", "ى": "ی", "ة": "ه", "ؤ": "و"})
_MARKS = re.compile(r"[\u064B-\u065F\u0670\u200c\u200d\u200e\u200f]")
_WORD = re.compile(r"[\w']+", re.UNICODE)
STOP = frozenset(
    """a an the and or but if of to in on at for with about from by is are was were be been
    being am i me my mine you your yours we our us it its this that these those what which
    who whom whose when where why how do does did done have has had having will would can
    could should shall may might must not no yes so than then there here just also very really
    please tell told say said know think thing things something anything sam remember again
    one some any all more most much many get got make made want like into out up down over
    دی رو را که و به از با در برای این اون آن من تو ما شما یه یک هم هست بود باشه کن کنم
    چی چه کی کجا چرا چطور می من رو بهت گفتم""".split()
)


def norm(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).translate(_ARABIC_TO_PERSIAN)
    return " ".join(_MARKS.sub("", text).lower().split())


def _stem(word: str) -> str:
    for suffix in ("ing", "ed", "es", "s", "ها", "های"):
        if len(word) > len(suffix) + 3 and word.endswith(suffix):
            return word[: -len(suffix)]
    return word


def tokens(text: str) -> frozenset[str]:
    return frozenset(
        _stem(w.strip("'"))
        for w in _WORD.findall(norm(text))
        if w not in STOP and len(w) > 1
    )


def slug(text: str) -> str:
    return re.sub(r"[^\w]+", "-", norm(text)).strip("-")[:60] or "item"


__all__ = [
    "GLOBAL",
    "IMPORTANCE_WEIGHT",
    "KIND_LABEL",
    "PROMOTE_AFTER",
    "Candidate",
    "ConsolidationReport",
    "Domain",
    "Evidence",
    "Importance",
    "Kind",
    "Layer",
    "LifeMemory",
    "ObserveReport",
    "Scored",
    "Source",
    "Status",
    "Temporal",
    "norm",
    "slug",
    "tokens",
]
