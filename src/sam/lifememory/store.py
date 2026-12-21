"""SQLite persistence for Personal Life Memory (migration V10 tables).

Parameterised SQL only. A memory, its evidence and its links are written in
one transaction; deleting a memory cascades to evidence and links (real
forgetting, with ``secure_delete`` on). The model never touches this store:
only ``LifeMemoryEngine`` (trusted code) does.
"""

from __future__ import annotations

import secrets
from datetime import datetime
from typing import Any

from sam.lifememory.models import (
    Domain,
    Evidence,
    Importance,
    Kind,
    Layer,
    LifeMemory,
    Source,
    Status,
    Temporal,
)
from sam.lifememory.policy import secret_like
from sam.storage.database import Database

_COLUMNS = (
    "memory_id, domain, kind, layer, content, subject, scope, temporal, importance, "
    "confidence, evidence_count, pinned, status, sensitive, source, created_at, "
    "updated_at, last_seen_at, valid_until, superseded_by"
)


def _ts(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _dt(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def _row(row: tuple[Any, ...]) -> LifeMemory:
    return LifeMemory(
        memory_id=row[0],
        domain=Domain(row[1]),
        kind=Kind(row[2]),
        layer=Layer(row[3]),
        content=row[4],
        subject=row[5],
        scope=row[6],
        temporal=Temporal(row[7]),
        importance=Importance(row[8]),
        confidence=float(row[9]),
        evidence_count=int(row[10]),
        pinned=bool(row[11]),
        status=Status(row[12]),
        sensitive=bool(row[13]),
        source=Source(row[14]),
        created_at=datetime.fromisoformat(row[15]),
        updated_at=datetime.fromisoformat(row[16]),
        last_seen_at=datetime.fromisoformat(row[17]),
        valid_until=_dt(row[18]),
        superseded_by=row[19],
    )


def new_id() -> str:
    return "mem-" + secrets.token_hex(8)


class LifeMemoryStore:
    def __init__(self, db: Database) -> None:
        self._db = db

    @property
    def db(self) -> Database:
        return self._db

    # ------------------------------------------------------------- reads
    def all(self, *, include_archived: bool = True) -> list[LifeMemory]:
        where = "" if include_archived else " WHERE status != 'archived'"
        return [
            _row(r)
            for r in self._db.query(f"SELECT {_COLUMNS} FROM life_memories{where}")
        ]  # nosec B608

    def get(self, memory_id: str) -> LifeMemory | None:
        rows = self._db.query(
            f"SELECT {_COLUMNS} FROM life_memories WHERE memory_id = ?",
            (memory_id,),  # nosec B608
        )
        return _row(rows[0]) if rows else None

    def by_subject(self, subject: str) -> list[LifeMemory]:
        return [
            _row(r)
            for r in self._db.query(
                f"SELECT {_COLUMNS} FROM life_memories WHERE subject = ?",
                (subject,),  # nosec B608
            )
        ]

    def evidence(self, memory_id: str, limit: int = 10) -> list[Evidence]:
        rows = self._db.query(
            "SELECT observed_at, source, conversation_ref, excerpt FROM life_memory_evidence "
            "WHERE memory_id = ? ORDER BY seq DESC LIMIT ?",
            (memory_id, limit),
        )
        return [Evidence(datetime.fromisoformat(r[0]), r[1], r[2], r[3]) for r in rows]

    def links(self, memory_id: str) -> list[tuple[str, str, str]]:
        return [
            (r[0], r[1], r[2])
            for r in self._db.query(
                "SELECT from_id, relation, to_id FROM life_memory_links "
                "WHERE from_id = ? OR to_id = ?",
                (memory_id, memory_id),
            )
        ]

    def count(self) -> int:
        return int(self._db.query("SELECT count(*) FROM life_memories")[0][0])

    # ------------------------------------------------------------ writes
    def put(self, memory: LifeMemory) -> None:
        if secret_like(memory.content) or (
            memory.subject and secret_like(memory.subject)
        ):
            raise ValueError("secret_like_content")  # defence in depth
        self._db.execute(
            f"INSERT INTO life_memories ({_COLUMNS}) "  # nosec B608
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
            # UPSERT, never REPLACE: REPLACE deletes the row first, and the
            # ON DELETE CASCADE would silently wipe its evidence and links.
            "ON CONFLICT(memory_id) DO UPDATE SET domain=excluded.domain, kind=excluded.kind, layer=excluded.layer, content=excluded.content, subject=excluded.subject, scope=excluded.scope, temporal=excluded.temporal, importance=excluded.importance, confidence=excluded.confidence, evidence_count=excluded.evidence_count, pinned=excluded.pinned, status=excluded.status, sensitive=excluded.sensitive, source=excluded.source, created_at=excluded.created_at, updated_at=excluded.updated_at, last_seen_at=excluded.last_seen_at, valid_until=excluded.valid_until, superseded_by=excluded.superseded_by",
            (
                memory.memory_id,
                memory.domain.value,
                memory.kind.value,
                memory.layer.value,
                memory.content,
                memory.subject,
                memory.scope,
                memory.temporal.value,
                memory.importance.value,
                round(memory.confidence, 3),
                memory.evidence_count,
                int(memory.pinned),
                memory.status.value,
                int(memory.sensitive),
                memory.source.value,
                _ts(memory.created_at),
                _ts(memory.updated_at),
                _ts(memory.last_seen_at),
                _ts(memory.valid_until),
                memory.superseded_by,
            ),
        )

    def add_evidence(
        self,
        memory_id: str,
        at: datetime,
        source: str,
        conversation_ref: str | None = None,
        excerpt: str | None = None,
    ) -> None:
        if excerpt and secret_like(excerpt):
            excerpt = None
        self._db.execute(
            "INSERT INTO life_memory_evidence (memory_id, observed_at, source, conversation_ref, excerpt) "
            "VALUES (?,?,?,?,?)",
            (
                memory_id,
                at.isoformat(),
                source,
                (conversation_ref or None) and conversation_ref[:64],
                excerpt[:240] if excerpt else None,
            ),
        )
        # Bounded provenance: keep the 20 newest observations per memory.
        self._db.execute(
            "DELETE FROM life_memory_evidence WHERE memory_id = ? AND seq NOT IN "
            "(SELECT seq FROM life_memory_evidence WHERE memory_id = ? ORDER BY seq DESC LIMIT 20)",
            (memory_id, memory_id),
        )

    def link(self, from_id: str, relation: str, to_id: str) -> None:
        if from_id == to_id:
            return
        self._db.execute(
            "INSERT OR IGNORE INTO life_memory_links (from_id, relation, to_id) VALUES (?,?,?)",
            (from_id, relation[:40], to_id),
        )

    def move_children(self, from_id: str, to_id: str) -> None:
        """Merge support: evidence and links follow the surviving memory."""

        self._db.execute(
            "UPDATE life_memory_evidence SET memory_id = ? WHERE memory_id = ?",
            (to_id, from_id),
        )
        for a, relation, b in self.links(from_id):
            self.link(
                to_id if a == from_id else a, relation, to_id if b == from_id else b
            )

    def delete(self, memory_id: str) -> bool:
        self._db.execute(
            "UPDATE life_memories SET superseded_by = NULL WHERE superseded_by = ?",
            (memory_id,),
        )
        return (
            self._db.execute(
                "DELETE FROM life_memories WHERE memory_id = ?", (memory_id,)
            )
            > 0
        )

    def delete_all(self) -> int:
        return self._db.execute("DELETE FROM life_memories")

    def transaction(self) -> Any:
        return self._db.transaction()


__all__ = ["LifeMemoryStore", "new_id"]
