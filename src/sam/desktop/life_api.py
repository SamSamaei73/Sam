"""Owner-only routes for Memory & Personalization and Sam's capabilities.

The owner's UI edits the owner's memory; a model never can (it has no route
and no handle). Every route requires the owner bridge token. Responses carry
memory content to the owner's own UI only; History/audit get content-free
entries.
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from sam.desktop.runtime import DesktopRuntime
from sam.desktop.security import owner_bridge_runtime
from sam.lifememory.models import GLOBAL, KIND_LABEL, Domain, LifeMemory

router = APIRouter(prefix="/desktop/v1", tags=["desktop-memory"])
_owner_runtime = Depends(owner_bridge_runtime)

SETTING_KEYS = (
    "memory.personal_reflection",
    "memory.temporary",
    "memory.temporary_uses_memory",
)


class _Req(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PersonalMemoryRequest(_Req):
    query: str | None = Field(default=None, max_length=300)
    include_archived: bool = True


class PersonalMemoryAction(_Req):
    action: Literal[
        "edit",
        "delete",
        "pin",
        "unpin",
        "outdated",
        "restore",
        "scope",
        "domain",
        "add",
        "why",
        "consolidate",
        "setting",
        "forget_all",
    ]
    memory_id: str | None = Field(default=None, pattern=r"^mem-[0-9a-f]{16}$")
    content: str | None = Field(default=None, min_length=3, max_length=1000)
    scope: str | None = Field(default=None, pattern=r"^(global|project:[\w-]{1,60})$")
    domain: Domain | None = None
    key: (
        Literal[
            "memory.personal_reflection",
            "memory.temporary",
            "memory.temporary_uses_memory",
        ]
        | None
    ) = None
    value: Literal["on", "off"] | None = None
    confirm: bool = False


class MemoryItemOut(BaseModel):
    memory_id: str
    domain: str
    kind: str
    kind_label: str
    layer: str
    content: str
    scope: str
    temporal: str
    importance: str
    confidence: float
    evidence_count: int
    pinned: bool
    status: str
    sensitive: bool
    source: str
    created_at: str
    last_seen_at: str
    valid_until: str | None = None
    superseded_by: str | None = None


class EvidenceOut(BaseModel):
    observed_at: str
    source: str
    excerpt: str | None = None


class SummarySection(BaseModel):
    key: str
    items: list[MemoryItemOut]


class PersonalMemoryResponse(BaseModel):
    status: str
    available: bool
    settings: dict[str, str] = Field(default_factory=dict)
    summary: list[SummarySection] = Field(default_factory=list)
    items: list[MemoryItemOut] = Field(default_factory=list)
    counts: dict[str, int] = Field(default_factory=dict)
    total: int = 0


class PersonalMemoryActionResponse(BaseModel):
    status: str
    reason_code: str | None = None
    item: MemoryItemOut | None = None
    evidence: list[EvidenceOut] = Field(default_factory=list)
    links: list[str] = Field(default_factory=list)
    report: dict[str, int] = Field(default_factory=dict)


class CapabilityOut(BaseModel):
    key: str
    name: str
    area: str
    state: str
    detail: str


class ProposalOut(BaseModel):
    proposal_id: str
    title: str
    area: str
    signal: str
    status: str
    security_critical: bool
    updated_at: str


class LessonOut(BaseModel):
    lesson_id: str
    area: str
    issue: str
    root_cause: str
    fix: str
    regression_tests: str


class ImprovementResponse(BaseModel):
    status: str
    capabilities: list[CapabilityOut] = Field(default_factory=list)
    proposals: list[ProposalOut] = Field(default_factory=list)
    lessons: list[LessonOut] = Field(default_factory=list)


def _item(m: LifeMemory) -> MemoryItemOut:
    return MemoryItemOut(
        memory_id=m.memory_id,
        domain=m.domain.value,
        kind=m.kind.value,
        kind_label=KIND_LABEL[m.kind],
        layer=m.layer.value,
        content=m.content,
        scope=m.scope,
        temporal=m.temporal.value,
        importance=m.importance.value,
        confidence=round(m.confidence, 2),
        evidence_count=m.evidence_count,
        pinned=m.pinned,
        status=m.status.value,
        sensitive=m.sensitive,
        source=m.source.value,
        created_at=m.created_at.isoformat(),
        last_seen_at=m.last_seen_at.isoformat(),
        valid_until=m.valid_until.isoformat() if m.valid_until else None,
        superseded_by=m.superseded_by,
    )


def _settings(runtime: DesktopRuntime) -> dict[str, str]:
    from sam.storage.settings import CHOICES

    return {
        key.removeprefix("memory."): runtime.owner_settings.choice(key)
        or CHOICES[key][0]
        for key in SETTING_KEYS
    }


@router.post("/memory/personal", response_model=PersonalMemoryResponse)
def personal_memory(
    payload: PersonalMemoryRequest, runtime: DesktopRuntime = _owner_runtime
) -> PersonalMemoryResponse:
    engine = getattr(runtime, "life_memory", None)
    if engine is None:
        return PersonalMemoryResponse(status="ok", available=False)
    memories = engine.store.all(include_archived=payload.include_archived)
    if payload.query:
        ranked = engine.retrieve(payload.query, limit=50)
        ids = {s.memory.memory_id for s in ranked}
        needle = payload.query.lower()
        memories = [
            m for m in memories if m.memory_id in ids or needle in m.content.lower()
        ]
    memories.sort(key=lambda m: (m.pinned, m.last_seen_at), reverse=True)
    counts: dict[str, int] = {}
    for m in memories:
        counts[m.domain.value] = counts.get(m.domain.value, 0) + 1
    summary = [
        SummarySection(key=key, items=[_item(m) for m in items])
        for key, items in engine.summary().items()
        if items
    ]
    return PersonalMemoryResponse(
        status="ok",
        available=True,
        settings=_settings(runtime),
        summary=summary,
        items=[_item(m) for m in memories[:500]],
        counts=counts,
        total=engine.store.count(),
    )


@router.post("/memory/personal/action", response_model=PersonalMemoryActionResponse)
def personal_memory_action(
    payload: PersonalMemoryAction, runtime: DesktopRuntime = _owner_runtime
) -> PersonalMemoryActionResponse:
    engine = getattr(runtime, "life_memory", None)
    if engine is None:
        return PersonalMemoryActionResponse(
            status="rejected", reason_code="unavailable"
        )

    def done(memory: LifeMemory | None, label: str) -> PersonalMemoryActionResponse:
        if memory is None:
            return PersonalMemoryActionResponse(
                status="rejected", reason_code="not_found"
            )
        runtime.activity.add("memory", label, "completed")
        return PersonalMemoryActionResponse(status="ok", item=_item(memory))

    action, mid = payload.action, payload.memory_id
    try:
        if action == "setting":
            if payload.key is None or payload.value is None:
                return PersonalMemoryActionResponse(
                    status="rejected", reason_code="invalid"
                )
            runtime.owner_settings.set_choice(payload.key, payload.value)
            runtime.activity.add("memory", "Memory setting changed", "completed")
            return PersonalMemoryActionResponse(status="ok")
        if action == "consolidate":
            report = engine.consolidate()
            runtime.activity.add("memory", "Memory consolidated", "completed")
            return PersonalMemoryActionResponse(
                status="ok",
                report={k: v for k, v in vars(report).items() if isinstance(v, int)},
            )
        if action == "forget_all":
            if not payload.confirm:
                return PersonalMemoryActionResponse(
                    status="rejected", reason_code="confirmation_required"
                )
            count = engine.store.delete_all()
            runtime.activity.add("memory", "All personal memory deleted", "completed")
            return PersonalMemoryActionResponse(status="ok", report={"deleted": count})
        if action == "add":
            if payload.content is None:
                return PersonalMemoryActionResponse(
                    status="rejected", reason_code="invalid"
                )
            return done(
                engine.add_manual(
                    payload.content,
                    payload.domain or Domain.PERSONAL_CONTEXT,
                    payload.scope or GLOBAL,
                ),
                "Memory added",
            )
        if mid is None:
            return PersonalMemoryActionResponse(
                status="rejected", reason_code="invalid"
            )
        if action == "why":
            why = engine.why(mid)
            if why is None:
                return PersonalMemoryActionResponse(
                    status="rejected", reason_code="not_found"
                )
            return PersonalMemoryActionResponse(
                status="ok",
                item=_item(why["memory"]),
                evidence=[
                    EvidenceOut(
                        observed_at=e.observed_at.isoformat(),
                        source=e.source,
                        excerpt=e.excerpt,
                    )
                    for e in why["evidence"]
                ],
                links=[f"{a} {rel} {b}" for a, rel, b in why["links"]],
            )
        if action == "delete":
            if not engine.delete(mid):
                return PersonalMemoryActionResponse(
                    status="rejected", reason_code="not_found"
                )
            runtime.activity.add("memory", "Memory deleted", "completed")
            return PersonalMemoryActionResponse(status="ok")
        if action == "edit":
            if payload.content is None:
                return PersonalMemoryActionResponse(
                    status="rejected", reason_code="invalid"
                )
            return done(engine.edit(mid, payload.content), "Memory corrected")
        if action in ("pin", "unpin"):
            return done(engine.set_pinned(mid, action == "pin"), "Memory pinned")
        if action == "outdated":
            return done(engine.mark_outdated(mid), "Memory marked outdated")
        if action == "restore":
            return done(engine.restore(mid), "Memory restored")
        if action == "scope":
            return done(
                engine.set_scope(mid, payload.scope or GLOBAL), "Memory scope changed"
            )
        if action == "domain" and payload.domain is not None:
            return done(engine.set_domain(mid, payload.domain), "Memory moved")
    except ValueError as error:
        return PersonalMemoryActionResponse(
            status="rejected", reason_code=str(error)[:40]
        )
    return PersonalMemoryActionResponse(status="rejected", reason_code="invalid")


@router.post("/improvement", response_model=ImprovementResponse)
def improvement(
    payload: _Req, runtime: DesktopRuntime = _owner_runtime
) -> ImprovementResponse:
    engine = getattr(runtime, "improvement", None)
    catalog = getattr(runtime, "capabilities", None)
    if engine is None or catalog is None:
        return ImprovementResponse(status="unavailable")
    return ImprovementResponse(
        status="ok",
        capabilities=[
            CapabilityOut(
                key=c.key,
                name=c.name,
                area=c.area,
                state=c.state.value,
                detail=c.detail,
            )
            for c in catalog.all()
        ],
        proposals=[
            ProposalOut(
                proposal_id=p.proposal_id,
                title=p.title,
                area=p.area,
                signal=p.signal,
                status=p.status,
                security_critical=p.security_critical,
                updated_at=p.updated_at.isoformat(),
            )
            for p in engine.proposals()
        ],
        lessons=[
            LessonOut(
                lesson_id=lesson.lesson_id,
                area=lesson.area,
                issue=lesson.issue,
                root_cause=lesson.root_cause,
                fix=lesson.fix,
                regression_tests=lesson.regression_tests,
            )
            for lesson in engine.lessons()
        ],
    )


__all__ = ["router"]
