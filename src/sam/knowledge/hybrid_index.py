"""Hybrid Knowledge index: BM25 keywords + local semantic vectors + scope.

Ranking is Reciprocal Rank Fusion of the BM25 ranking and the cosine
ranking (k=60), so an exact technical term and a paraphrase both surface.
Metadata filtering (collection, one resource, or an owner-selected set of
resources) is applied BEFORE ranking: an out-of-scope chunk can never be
returned. Each match also carries its raw semantic and keyword signals, so the
grounding step can decide whether anything is actually relevant.

Vectors are derived data, persisted in ``knowledge_vectors`` (keyed by chunk
id, embedding-model id and the chunk text's SHA-256) so a restart does not
re-embed a library; a stale or missing vector is recomputed. Removing a
resource removes its postings, vectors and persisted rows together. If the
embedding model is not installed the index is keyword-only (and says so).

Tokenisation is Unicode-aware (``\\w+``), so Persian text is searchable too.
Deterministic: ties break by (resource_id, sequence_index).
"""

from __future__ import annotations

import hashlib
import math
import re
import threading
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from typing import Any, Literal, Protocol

from sam.knowledge.index import IndexMatch
from sam.knowledge.models import DocumentChunk

_TOKEN = re.compile(r"\w+", re.UNICODE)
_STOP = frozenset(
    "a an and are as at be by for from has have how i in is it its of on or that "
    "the this to was were what when where which who why will with you your my me "
    "does do did about say says said".split()
)
RRF_K = 60
BM25_K1 = 1.4
BM25_B = 0.75


def tokenize(text: str) -> list[str]:
    return [
        t
        for t in (m.group(0).casefold() for m in _TOKEN.finditer(text))
        if t not in _STOP and len(t) > 1
    ]


class Embedder(Protocol):
    model_id: str

    def available(self) -> bool: ...

    def embed(
        self,
        texts: Sequence[str],
        kind: Literal["query", "passage"] = "passage",
        *,
        on_batch: Callable[[int], None] | None = None,
    ) -> list[Any]: ...


class VectorStore(Protocol):
    def load(self, model: str) -> dict[str, tuple[str, str, bytes]]: ...

    def save(self, rows: list[tuple[str, str, str, str, bytes]]) -> None: ...

    def delete_resource(self, resource_id: str) -> None: ...


@dataclass(frozen=True)
class HybridMatch(IndexMatch):
    semantic: float | None = None
    keyword: float = 0.0


# Per-thread ingestion hooks (progress + cancellation) set by the job runner.
_HOOKS = threading.local()


def set_job_hooks(
    progress: Callable[[int, int], None] | None, cancelled: Callable[[], bool] | None
) -> None:
    _HOOKS.progress = progress
    _HOOKS.cancelled = cancelled


class IndexCancelled(RuntimeError):
    pass


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class HybridKnowledgeIndex:
    def __init__(self, embedder: Embedder | None, vectors: VectorStore | None = None):
        self._embedder = embedder
        self._vectors = vectors
        self._lock = threading.RLock()
        self._chunks: dict[str, DocumentChunk] = {}
        self._tf: dict[str, Counter[str]] = {}
        self._len: dict[str, int] = {}
        self._df: Counter[str] = Counter()
        self._postings: dict[str, set[str]] = defaultdict(set)
        self._vec: dict[str, Any] = {}
        self._by_resource: dict[str, set[str]] = defaultdict(set)
        self._persisted: dict[str, tuple[str, str, bytes]] = {}
        if vectors is not None and embedder is not None:
            try:
                self._persisted = vectors.load(embedder.model_id)
            except Exception:  # noqa: BLE001 - derived data: recompute instead
                self._persisted = {}

    # ------------------------------------------------------------ status
    @property
    def semantic(self) -> bool:
        return self._embedder is not None and self._embedder.available()

    def chunk_count(self) -> int:
        with self._lock:
            return len(self._chunks)

    # ------------------------------------------------------------ writes
    def index_chunks(self, chunks: tuple[DocumentChunk, ...]) -> None:
        if not chunks:
            return
        vectors = self._vectors_for(chunks)
        with self._lock:
            for chunk in chunks:
                self._remove_chunk(chunk.chunk_id)
                tokens = tokenize(chunk.text)
                tf = Counter(tokens)
                self._chunks[chunk.chunk_id] = chunk
                self._tf[chunk.chunk_id] = tf
                self._len[chunk.chunk_id] = len(tokens)
                for term in tf:
                    self._df[term] += 1
                    self._postings[term].add(chunk.chunk_id)
                self._by_resource[chunk.resource_id].add(chunk.chunk_id)
                if chunk.chunk_id in vectors:
                    self._vec[chunk.chunk_id] = vectors[chunk.chunk_id]

    def _vectors_for(self, chunks: tuple[DocumentChunk, ...]) -> dict[str, Any]:
        if not self.semantic:
            return {}
        import numpy as np

        assert self._embedder is not None
        model = self._embedder.model_id
        result: dict[str, Any] = {}
        missing: list[DocumentChunk] = []
        for chunk in chunks:
            row = self._persisted.get(chunk.chunk_id)
            if row is not None and row[1] == _sha(chunk.text):
                result[chunk.chunk_id] = np.frombuffer(row[2], dtype=np.float32)
            else:
                missing.append(chunk)
        progress = getattr(_HOOKS, "progress", None)
        cancelled = getattr(_HOOKS, "cancelled", None)
        done = len(chunks) - len(missing)
        total = len(chunks)
        if progress:
            progress(done, total)

        def on_batch(n: int) -> None:
            nonlocal done
            done += n
            if progress:
                progress(done, total)
            if cancelled and cancelled():
                raise IndexCancelled()

        if missing:
            if cancelled and cancelled():
                raise IndexCancelled()
            embedded = self._embedder.embed(
                [c.text for c in missing], "passage", on_batch=on_batch
            )
            rows = []
            for chunk, vector in zip(missing, embedded, strict=True):
                result[chunk.chunk_id] = vector
                rows.append(
                    (
                        chunk.chunk_id,
                        chunk.resource_id,
                        model,
                        _sha(chunk.text),
                        vector.astype("float32").tobytes(),
                    )
                )
            if self._vectors is not None:
                self._vectors.save(rows)
            for chunk_id, resource_id, _m, digest, blob in rows:
                self._persisted[chunk_id] = (resource_id, digest, blob)
        return result

    def _remove_chunk(self, chunk_id: str) -> None:
        chunk = self._chunks.pop(chunk_id, None)
        if chunk is None:
            return
        for term in self._tf.pop(chunk_id, Counter()):
            self._df[term] -= 1
            if self._df[term] <= 0:
                del self._df[term]
            self._postings[term].discard(chunk_id)
            if not self._postings[term]:
                del self._postings[term]
        self._len.pop(chunk_id, None)
        self._vec.pop(chunk_id, None)
        self._by_resource[chunk.resource_id].discard(chunk_id)

    def remove_resource(self, resource_id: str) -> None:
        with self._lock:
            for chunk_id in list(self._by_resource.get(resource_id, ())):
                self._remove_chunk(chunk_id)
                self._persisted.pop(chunk_id, None)
            self._by_resource.pop(resource_id, None)
            for chunk_id in [
                k for k, v in self._persisted.items() if v[0] == resource_id
            ]:
                del self._persisted[chunk_id]
        if self._vectors is not None:
            self._vectors.delete_resource(resource_id)

    # ------------------------------------------------------------ search
    def search(
        self,
        *,
        collection_id: str | None,
        resource_id: str | None,
        query: str,
        limit: int,
        resource_ids: Iterable[str] | None = None,
    ) -> tuple[HybridMatch, ...]:
        scope = set(resource_ids) if resource_ids is not None else None
        terms = tokenize(query)
        query_vec = None
        if self.semantic and query.strip():
            assert self._embedder is not None
            try:
                query_vec = self._embedder.embed([query], "query")[0]
            except Exception:  # noqa: BLE001 - degrade to keyword-only
                query_vec = None
        with self._lock:

            def allowed(chunk: DocumentChunk) -> bool:
                return (
                    (collection_id is None or chunk.collection_id == collection_id)
                    and (resource_id is None or chunk.resource_id == resource_id)
                    and (scope is None or chunk.resource_id in scope)
                )

            n = len(self._chunks) or 1
            avg = (sum(self._len.values()) / n) or 1.0
            keyword: dict[str, float] = defaultdict(float)
            for term in set(terms):
                ids = self._postings.get(term)
                if not ids:
                    continue
                idf = math.log(1 + (n - len(ids) + 0.5) / (len(ids) + 0.5))
                for chunk_id in ids:
                    tf = self._tf[chunk_id][term]
                    norm = tf + BM25_K1 * (
                        1 - BM25_B + BM25_B * self._len[chunk_id] / avg
                    )
                    keyword[chunk_id] += idf * tf * (BM25_K1 + 1) / norm
            keyword = {k: v for k, v in keyword.items() if allowed(self._chunks[k])}
            semantic: dict[str, float] = {}
            if query_vec is not None:
                for chunk_id, vector in self._vec.items():
                    if allowed(self._chunks[chunk_id]):
                        semantic[chunk_id] = float(vector @ query_vec)

            def order(key: str) -> tuple[str, int]:
                chunk = self._chunks[key]
                return (chunk.resource_id, chunk.sequence_index)

            fused: dict[str, float] = defaultdict(float)
            for ranking in (keyword, semantic):
                ranked = sorted(ranking, key=lambda k: (-ranking[k], order(k)))
                for rank, chunk_id in enumerate(ranked[: max(limit * 4, 40)]):
                    fused[chunk_id] += 1.0 / (RRF_K + rank + 1)
            best = sorted(fused, key=lambda k: (-fused[k], order(k)))[:limit]
            return tuple(
                HybridMatch(
                    chunk_id=k,
                    resource_id=self._chunks[k].resource_id,
                    score=round(fused[k], 6),
                    semantic=semantic.get(k),
                    keyword=round(keyword.get(k, 0.0), 4),
                )
                for k in best
            )


class SQLiteVectorStore:
    def __init__(self, db: Any) -> None:
        self._db = db

    def load(self, model: str) -> dict[str, tuple[str, str, bytes]]:
        rows = self._db.query(
            "SELECT chunk_id, resource_id, text_sha256, vector FROM knowledge_vectors"
            " WHERE model = ?",
            (model,),
        )
        return {str(r[0]): (str(r[1]), str(r[2]), bytes(r[3])) for r in rows}

    def save(self, rows: list[tuple[str, str, str, str, bytes]]) -> None:
        with self._db.transaction() as conn:
            conn.executemany(
                "INSERT INTO knowledge_vectors"
                " (chunk_id, resource_id, model, text_sha256, vector)"
                " VALUES (?, ?, ?, ?, ?) ON CONFLICT (chunk_id) DO UPDATE SET"
                " resource_id = excluded.resource_id, model = excluded.model,"
                " text_sha256 = excluded.text_sha256, vector = excluded.vector",
                rows,
            )

    def delete_resource(self, resource_id: str) -> None:
        self._db.execute(
            "DELETE FROM knowledge_vectors WHERE resource_id = ?", (resource_id,)
        )

    def count(self, resource_id: str | None = None) -> int:
        if resource_id is None:
            return int(self._db.query("SELECT COUNT(*) FROM knowledge_vectors")[0][0])
        return int(
            self._db.query(
                "SELECT COUNT(*) FROM knowledge_vectors WHERE resource_id = ?",
                (resource_id,),
            )[0][0]
        )


__all__ = [
    "HybridKnowledgeIndex",
    "HybridMatch",
    "IndexCancelled",
    "SQLiteVectorStore",
    "set_job_hooks",
    "tokenize",
]
