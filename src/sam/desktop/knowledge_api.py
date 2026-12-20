"""Knowledge Library routes: import (background), progress, cancel, replace,
details/preview, scoped search, reindex, scope selection, embedding model.

Owner-bound (refused in Guest Mode) like every Knowledge route. Every read
and write goes through ``KnowledgeEngine`` and therefore PermissionEngine;
deletion stays on the existing confirmed ``/knowledge/remove`` route, and a
replace asks PermissionEngine for the DELETE of the old version (owner
confirmation) before any work starts. Nothing here returns embeddings,
internal chunk ids or full document text: details show a bounded preview.
"""

from __future__ import annotations

import base64
import binascii
import threading
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from sam.desktop.knowledge_jobs import ImportJob, KnowledgeImportJobs
from sam.desktop.models import OperationResult
from sam.desktop.runtime import KNOWLEDGE_COLLECTION, DesktopRuntime
from sam.desktop.security import owner_bridge_runtime
from sam.knowledge.grounding import Grounding, ground
from sam.knowledge.models import (
    MAX_RESOURCE_SIZE_BYTES,
    GetResourceRequest,
    IngestResourceRequest,
    KnowledgeResource,
    ListResourcesRequest,
    ResourceSourceKind,
    ResourceType,
    RetrievalQuery,
    RetrieveRequest,
)

router = APIRouter(prefix="/desktop/v1/knowledge/library", tags=["knowledge-library"])
_owner_runtime = Depends(owner_bridge_runtime)

MAX_LIBRARY_BASE64 = (MAX_RESOURCE_SIZE_BYTES * 4) // 3 + 8
_ID = r"^[A-Za-z0-9_.:\-]{1,100}$"
_TYPES = Literal["pdf", "txt", "markdown", "docx"]


class _Req(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ImportRequest(_Req):
    name: str = Field(min_length=1, max_length=300)
    resource_type: _TYPES
    content_base64: str = Field(min_length=1, max_length=MAX_LIBRARY_BASE64)
    replaces: str | None = Field(default=None, pattern=_ID)
    confirmation_id: str | None = Field(default=None, max_length=100)


class JobRequest(_Req):
    job_id: str = Field(pattern=r"^[0-9a-f]{32}$")


class ResourceRequest(_Req):
    resource_id: str = Field(pattern=_ID)


class SearchRequest(_Req):
    query: str = Field(min_length=1, max_length=1000)
    resource_ids: list[str] | None = Field(default=None, max_length=200)
    top_k: int = Field(default=8, ge=1, le=20)


class ScopeRequest(_Req):
    resource_ids: list[str] | None = Field(default=None, max_length=200)


class LibraryItem(BaseModel):
    item_id: str
    resource_id: str | None = None
    job_id: str | None = None
    title: str
    file_type: str
    size_bytes: int
    added_at: str | None = None
    state: Literal[
        "queued", "parsing", "indexing", "ready", "failed", "needs_ocr", "cancelled"
    ]
    progress: float | None = None
    page_count: int | None = None
    image_only_pages: int = 0
    passages: int | None = None
    reason_code: str | None = None
    replaces: str | None = None


class LibraryResponse(OperationResult):
    items: list[LibraryItem] = []
    search_mode: Literal["hybrid", "keyword"] = "keyword"
    embedding_model: str | None = None
    embedding_state: Literal["ready", "not_installed", "installing", "failed"] = (
        "not_installed"
    )
    processing: Literal["local"] = "local"
    scope: list[str] | None = None


class ImportResponse(OperationResult):
    job_id: str | None = None
    state: str | None = None
    resource_id: str | None = None
    duplicate_of: str | None = None


class PreviewPassage(BaseModel):
    page: int | None = None
    section: str | None = None
    text: str


class DetailResponse(OperationResult):
    item: LibraryItem | None = None
    author: str | None = None
    language: str | None = None
    source: str | None = None
    stored_copy: bool = False
    preview: list[PreviewPassage] = []


class SearchHit(BaseModel):
    resource_id: str
    document: str
    page: int | None = None
    section: str | None = None
    snippet: str
    relevance: float


class SearchResponse(OperationResult):
    hits: list[SearchHit] = []


# ------------------------------------------------------------------ state

_INSTALL_LOCK = threading.Lock()
_install_state: dict[str, str] = {}


def jobs_for(runtime: DesktopRuntime) -> KnowledgeImportJobs:
    jobs = getattr(runtime, "knowledge_jobs", None)
    if jobs is None:
        jobs = KnowledgeImportJobs(lambda: runtime.knowledge)
        runtime.knowledge_jobs = jobs  # type: ignore[attr-defined]
    return jobs


def scope_for(runtime: DesktopRuntime) -> tuple[str, ...] | None:
    return getattr(runtime, "knowledge_scope", None)


def ground_for(runtime: DesktopRuntime, question: str) -> Grounding:
    """Knowledge grounding for an OWNER question (chat or voice)."""

    index = getattr(runtime, "knowledge_index", None)
    return ground(
        runtime.knowledge,
        runtime.principal,
        question,
        collection_id=KNOWLEDGE_COLLECTION,
        scope=scope_for(runtime),
        semantic_available=bool(index is not None and index.semantic),
    )


def _item(resource: KnowledgeResource) -> LibraryItem:
    return LibraryItem(
        item_id=resource.resource_id,
        resource_id=resource.resource_id,
        title=resource.metadata.title or resource.name,
        file_type=resource.resource_type.value,
        size_bytes=resource.size_bytes,
        added_at=resource.created_at.isoformat(),
        state="ready",
        progress=1.0,
        page_count=resource.page_count,
        image_only_pages=resource.image_only_pages,
        passages=resource.chunk_count,
        replaces=resource.replaces,
    )


def _job_item(job: ImportJob) -> LibraryItem:
    return LibraryItem(
        item_id=job.job_id,
        job_id=job.job_id,
        title=job.name,
        file_type=job.resource_type,
        size_bytes=job.size_bytes,
        state=job.state,  # type: ignore[arg-type]
        progress=job.progress,
        reason_code=job.reason_code,
        replaces=job.replaces,
    )


def _embedding(runtime: DesktopRuntime) -> tuple[str, str | None, str]:
    index = getattr(runtime, "knowledge_index", None)
    state = _install_state.get("state")
    if index is not None and index.semantic:
        return "hybrid", "multilingual-e5-small (local)", "ready"
    if state in ("installing", "failed"):
        return "keyword", None, state
    return "keyword", None, "not_installed"


# ----------------------------------------------------------------- routes


@router.get("", response_model=LibraryResponse)
def library(runtime: DesktopRuntime = _owner_runtime) -> LibraryResponse:
    result = runtime.knowledge.list_resources(
        ListResourcesRequest(
            principal=runtime.principal, collection_id=KNOWLEDGE_COLLECTION
        )
    )
    if result.outcome.value != "success":
        return LibraryResponse(status="denied", reason_code="permission_denied")
    items = [_job_item(j) for j in jobs_for(runtime).visible()]
    items += [
        _item(r)
        for r in sorted(result.resources, key=lambda r: r.created_at, reverse=True)
    ]
    mode, model, state = _embedding(runtime)
    scope = scope_for(runtime)
    return LibraryResponse(
        status="ok",
        items=items,
        search_mode=mode,  # type: ignore[arg-type]
        embedding_model=model,
        embedding_state=state,  # type: ignore[arg-type]
        scope=list(scope) if scope else None,
    )


@router.post("/import", response_model=ImportResponse)
def import_document(
    payload: ImportRequest, runtime: DesktopRuntime = _owner_runtime
) -> ImportResponse:
    try:
        content = base64.b64decode(payload.content_base64, validate=True)
    except (binascii.Error, ValueError):
        return ImportResponse(status="rejected", reason_code="invalid_encoding")
    if not content or len(content) > MAX_RESOURCE_SIZE_BYTES:
        return ImportResponse(status="rejected", reason_code="resource_too_large")
    try:
        request = IngestResourceRequest(
            principal=runtime.principal,
            collection_id=KNOWLEDGE_COLLECTION,
            name=payload.name,
            declared_resource_type=ResourceType(payload.resource_type),
            source_kind=ResourceSourceKind.UPLOAD,
            source_label=payload.name,
            content=content,
        )
    except ValidationError:
        return ImportResponse(status="rejected", reason_code="validation_error")
    job = jobs_for(runtime).start(
        request,
        resource_type=payload.resource_type,
        replaces=payload.replaces,
        confirmation_id=payload.confirmation_id,
    )
    runtime.activity.add(
        "knowledge",
        "Knowledge replace" if payload.replaces else "Knowledge import",
        job.state,
    )
    if job.state == "confirmation_required":
        from sam.desktop.api import _challenge

        return ImportResponse(
            status="confirmation_required",
            reason_code="confirmation_required",
            message="Replacing a document removes the old version. Confirm first.",
            challenge=_challenge(runtime, job.confirmation_id),
            job_id=job.job_id,
            state=job.state,
        )
    if job.state == "duplicate":
        return ImportResponse(
            status="ok",
            reason_code="duplicate_resource",
            job_id=job.job_id,
            state=job.state,
            duplicate_of=job.duplicate_of,
        )
    if job.state == "failed" and job.reason_code in (
        "permission_denied",
        "confirmation_invalid",
    ):
        return ImportResponse(
            status="denied", reason_code=job.reason_code, job_id=job.job_id
        )
    return ImportResponse(
        status="ok",
        job_id=job.job_id,
        state=job.state,
        resource_id=job.resource_id,
    )


@router.post("/cancel", response_model=OperationResult)
def cancel(
    payload: JobRequest, runtime: DesktopRuntime = _owner_runtime
) -> OperationResult:
    ok = jobs_for(runtime).cancel(payload.job_id)
    return OperationResult(
        status="ok" if ok else "rejected", reason_code=None if ok else "not_running"
    )


@router.post("/dismiss", response_model=OperationResult)
def dismiss(
    payload: JobRequest, runtime: DesktopRuntime = _owner_runtime
) -> OperationResult:
    jobs_for(runtime).dismiss(payload.job_id)
    return OperationResult(status="ok")


@router.post("/detail", response_model=DetailResponse)
def detail(
    payload: ResourceRequest, runtime: DesktopRuntime = _owner_runtime
) -> DetailResponse:
    result, chunks = runtime.knowledge.preview(
        GetResourceRequest(
            principal=runtime.principal,
            collection_id=KNOWLEDGE_COLLECTION,
            resource_id=payload.resource_id,
        )
    )
    if result.resource is None:
        return DetailResponse(
            status="rejected"
            if result.permission_outcome.value == "allow"
            else "denied",
            reason_code=result.error_category.value
            if result.error_category
            else "resource_not_found",
        )
    resource = result.resource
    return DetailResponse(
        status="ok",
        item=_item(resource),
        author=resource.metadata.author,
        language=resource.metadata.language,
        source=resource.source_kind.value,
        # Sam keeps its own private copy of the imported file (never a path).
        stored_copy=runtime.knowledge.has_original(resource.resource_id),
        preview=[
            PreviewPassage(
                page=c.location.page_number,
                section=c.location.section_title,
                text=c.text[:900],
            )
            for c in chunks
        ],
    )


@router.post("/search", response_model=SearchResponse)
def search(
    payload: SearchRequest, runtime: DesktopRuntime = _owner_runtime
) -> SearchResponse:
    try:
        query = RetrievalQuery(
            query=payload.query,
            collection_id=KNOWLEDGE_COLLECTION,
            top_k=payload.top_k,
            resource_ids=tuple(payload.resource_ids) if payload.resource_ids else None,
        )
    except ValidationError:
        return SearchResponse(status="rejected", reason_code="text_invalid")
    outcome = runtime.knowledge.retrieve(
        RetrieveRequest(principal=runtime.principal, query=query)
    )
    runtime.activity.add(
        "knowledge", "Knowledge searched", outcome.permission_outcome.value
    )
    if outcome.outcome.value != "success":
        return SearchResponse(status="denied", reason_code="permission_denied")
    best = max((r.score for r in outcome.results), default=1.0) or 1.0
    return SearchResponse(
        status="ok",
        hits=[
            SearchHit(
                resource_id=r.resource.resource_id,
                document=r.resource.metadata.title or r.resource.name,
                page=r.location.page_number,
                section=r.location.section_title,
                snippet=r.chunk.text[:400],
                relevance=round(r.score / best, 3),
            )
            for r in outcome.results
        ],
    )


@router.post("/reindex", response_model=OperationResult)
def reindex(
    payload: ResourceRequest, runtime: DesktopRuntime = _owner_runtime
) -> OperationResult:
    result = runtime.knowledge.reindex(
        GetResourceRequest(
            principal=runtime.principal,
            collection_id=KNOWLEDGE_COLLECTION,
            resource_id=payload.resource_id,
        )
    )
    runtime.activity.add("knowledge", "Knowledge reindexed", result.outcome.value)
    ok = result.resource is not None
    return OperationResult(
        status="ok" if ok else "rejected",
        reason_code=None if ok else "resource_not_found",
    )


@router.post("/scope", response_model=LibraryResponse)
def set_scope(
    payload: ScopeRequest, runtime: DesktopRuntime = _owner_runtime
) -> LibraryResponse:
    """Owner-selected retrieval scope for chat and voice answers (session).
    A filter applied inside the index; None means all Knowledge."""

    ids = tuple(dict.fromkeys(payload.resource_ids or ())) or None
    runtime.knowledge_scope = ids
    runtime.activity.add("knowledge", "Knowledge scope", "selected" if ids else "all")
    return library(runtime)


@router.post("/install-model", response_model=LibraryResponse)
def install_embedding_model(
    runtime: DesktopRuntime = _owner_runtime,
) -> LibraryResponse:
    """Download the pinned, hash-verified LOCAL embedding model (the model
    only: no document data is sent anywhere), then index existing documents."""

    index = getattr(runtime, "knowledge_index", None)

    def work() -> None:
        from sam.knowledge.embeddings_local import EMBEDDING_MODEL
        from sam.voice_local.install import _HttpxSource, install_models
        from sam.voice_local.registry import default_model_root

        try:
            source = _HttpxSource()
            try:
                install_models((EMBEDDING_MODEL,), default_model_root(), source)
            finally:
                source.close()
            embedder = getattr(index, "_embedder", None)
            if embedder is not None:
                embedder.reset()
            from sam.storage.knowledge import SQLiteKnowledgeStore, rebuild_index

            store = getattr(runtime.knowledge, "_store", None)
            if index is not None and isinstance(store, SQLiteKnowledgeStore):
                rebuild_index(store, index)
            _install_state["state"] = "ready"
        except Exception:  # noqa: BLE001 - reason code only
            _install_state["state"] = "failed"

    with _INSTALL_LOCK:
        if _install_state.get("state") != "installing" and not (
            index is not None and index.semantic
        ):
            _install_state["state"] = "installing"
            threading.Thread(target=work, name="embedding-install", daemon=True).start()
    return library(runtime)


__all__ = ["ground_for", "jobs_for", "router", "scope_for"]
