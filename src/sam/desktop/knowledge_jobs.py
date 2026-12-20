"""Background Knowledge Library imports: progress, cancellation, honest states.

One worker thread processes imports in order, so a large book never blocks
the bridge or the UI and never starves voice. Every job goes through
``KnowledgeEngine.ingest`` / ``replace_resource``, i.e. through
PermissionEngine, exactly like a synchronous ingest: this module only adds
scheduling and progress reporting, never authority.

States: queued → parsing → indexing (with chunk progress) → ready, or
failed / needs_ocr / cancelled / duplicate / confirmation_required.
Job records are in memory (bounded); a failed import keeps no document data.
"""

from __future__ import annotations

import threading
import time
import uuid
from collections import OrderedDict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Literal

from sam.knowledge.engine import KnowledgeEngine
from sam.knowledge.hybrid_index import set_job_hooks
from sam.knowledge.models import (
    IngestionResult,
    IngestionStatus,
    IngestResourceRequest,
    KnowledgeErrorCategory,
)

JobState = Literal[
    "queued",
    "parsing",
    "indexing",
    "ready",
    "failed",
    "needs_ocr",
    "cancelled",
    "duplicate",
    "confirmation_required",
]
TERMINAL = frozenset(
    {"ready", "failed", "needs_ocr", "cancelled", "duplicate", "confirmation_required"}
)
MAX_JOBS = 50


@dataclass
class ImportJob:
    job_id: str
    name: str
    resource_type: str
    size_bytes: int
    replaces: str | None
    state: JobState = "queued"
    done: int = 0
    total: int = 0
    reason_code: str | None = None
    resource_id: str | None = None
    duplicate_of: str | None = None
    confirmation_id: str | None = None
    created: float = field(default_factory=time.time)
    cancel: threading.Event = field(default_factory=threading.Event)
    gated: threading.Event = field(default_factory=threading.Event)

    @property
    def progress(self) -> float | None:
        if self.state == "ready":
            return 1.0
        if self.state == "indexing" and self.total:
            return min(1.0, self.done / self.total)
        return None


class KnowledgeImportJobs:
    def __init__(self, engine_for: Callable[[], KnowledgeEngine]) -> None:
        self._engine_for = engine_for
        self._jobs: OrderedDict[str, ImportJob] = OrderedDict()
        self._lock = threading.RLock()
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="knowledge")

    def start(
        self,
        request: IngestResourceRequest,
        *,
        resource_type: str,
        replaces: str | None,
        confirmation_id: str | None,
        wait_for_gate: float = 10.0,
    ) -> ImportJob:
        job = ImportJob(
            job_id=uuid.uuid4().hex,
            name=request.name,
            resource_type=resource_type,
            size_bytes=len(request.content),
            replaces=replaces,
        )
        with self._lock:
            self._jobs[job.job_id] = job
            while len(self._jobs) > MAX_JOBS:
                oldest = next(iter(self._jobs.values()))
                if oldest.state not in TERMINAL:
                    break
                self._jobs.popitem(last=False)
        self._pool.submit(self._run, job, request, confirmation_id)
        # Wait briefly for PermissionEngine's decision so a confirmation
        # request can be answered in the same round trip.
        job.gated.wait(wait_for_gate)
        return job

    def _run(
        self, job: ImportJob, request: IngestResourceRequest, confirmation: str | None
    ) -> None:
        engine = self._engine_for()

        def stage(name: str) -> None:
            job.gated.set()
            if job.cancel.is_set():
                raise _Cancelled()
            job.state = "parsing" if name == "parsing" else "indexing"

        def progress(done: int, total: int) -> None:
            job.done, job.total = done, total

        set_job_hooks(progress, job.cancel.is_set)
        try:
            if job.cancel.is_set():
                job.state = "cancelled"
                return
            if job.replaces:
                result = engine.replace_resource(
                    request,
                    old_resource_id=job.replaces,
                    confirmation_id=confirmation,
                    on_stage=stage,
                )
            else:
                result = engine.ingest(
                    request, confirmation_id=confirmation, on_stage=stage
                )
            self._finish(job, result)
        except Exception:  # noqa: BLE001 - never leak an exception to the pool
            job.state = "failed"
            job.reason_code = "internal_error"
        finally:
            set_job_hooks(None, None)
            job.gated.set()

    def _finish(self, job: ImportJob, result: IngestionResult) -> None:
        category = result.error_category
        if result.status is IngestionStatus.SUCCESS and result.resource is not None:
            job.state = "ready"
            job.resource_id = result.resource.resource_id
        elif result.status is IngestionStatus.DUPLICATE:
            job.state = "duplicate"
            job.duplicate_of = result.duplicate_of
        elif category is KnowledgeErrorCategory.CONFIRMATION_REQUIRED:
            job.state = "confirmation_required"
            job.confirmation_id = result.confirmation_id
        elif job.cancel.is_set() or category is KnowledgeErrorCategory.CANCELLED:
            job.state = "cancelled"
        elif category is KnowledgeErrorCategory.OCR_REQUIRED:
            job.state = "needs_ocr"
            job.reason_code = category.value
        else:
            job.state = "failed"
            job.reason_code = category.value if category else "internal_error"

    def cancel(self, job_id: str) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
        if job is None or job.state in TERMINAL:
            return False
        job.cancel.set()
        return True

    def get(self, job_id: str) -> ImportJob | None:
        with self._lock:
            return self._jobs.get(job_id)

    def visible(self) -> list[ImportJob]:
        """Jobs the library should show: in progress, or ended without
        producing a document (failed, needs OCR, cancelled)."""

        with self._lock:
            return [
                j
                for j in self._jobs.values()
                if j.state not in ("ready", "duplicate", "confirmation_required")
            ]

    def dismiss(self, job_id: str) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is not None and job.state in TERMINAL:
                del self._jobs[job_id]

    def wait_idle(self, timeout: float = 120.0) -> bool:
        """Test/diagnostic helper: wait until no job is running."""

        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self._lock:
                if all(j.state in TERMINAL for j in self._jobs.values()):
                    return True
            time.sleep(0.02)
        return False


class _Cancelled(Exception):
    pass


__all__ = ["TERMINAL", "ImportJob", "KnowledgeImportJobs"]
