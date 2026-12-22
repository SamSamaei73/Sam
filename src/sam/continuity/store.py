"""SQLite persistence for conversation threads (migration V11).

Readable History lives here on this Mac: the owner's words and Sam's replies,
bounded. Secret-looking text is never stored (a placeholder is kept so the
transcript still reads in order). Deleting a thread cascades to its turns and
checkpoint (``secure_delete`` on). Only trusted Sam code reaches this store;
no model has a handle to it.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from sam.lifememory.policy import secret_like
from sam.storage.database import Database
from sam.voice.models import utc_now

THREAD_ID = re.compile(r"^[0-9a-f]{32}$")
MAX_TURN_CHARS = 8000
MAX_TURNS_PER_THREAD = 400
MAX_THREADS = 500
NOT_SAVED = {
    "en": "(Not saved: it looked like a password, key or code.)",
    "fa": "(ذخیره نشد: شبیه رمز، کلید یا کد بود.)",
}

Role = Literal["owner", "sam"]
Channel = Literal["text", "voice"]


@dataclass(frozen=True)
class Turn:
    seq: int
    role: Role
    channel: Channel
    content: str
    language: str | None
    created_at: datetime


@dataclass(frozen=True)
class Thread:
    thread_id: str
    title: str
    created_at: datetime
    updated_at: datetime
    turn_count: int


@dataclass(frozen=True)
class Checkpoint:
    thread_id: str
    title: str
    summary: str
    open_items: str
    turn_count: int
    reason: str
    updated_at: datetime


def valid_thread_id(value: str | None) -> bool:
    return bool(value) and THREAD_ID.match(value or "") is not None


def title_from(text: str) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return "New conversation"
    return text if len(text) <= 60 else text[:59].rstrip() + "…"


class ConversationStore:
    def __init__(
        self, db: Database, *, clock: Callable[[], datetime] = utc_now
    ) -> None:
        self._db = db
        self._clock = clock

    # ------------------------------------------------------------ threads

    def ensure(self, thread_id: str, title: str | None = None) -> None:
        if not valid_thread_id(thread_id):
            raise ValueError("invalid thread id")
        now = self._clock().isoformat()
        self._db.execute(
            "INSERT INTO conversation_threads (thread_id, title, created_at, updated_at)"
            " VALUES (?, ?, ?, ?) ON CONFLICT(thread_id) DO NOTHING",
            (thread_id, title_from(title or ""), now, now),
        )

    def threads(self, limit: int = 50) -> list[Thread]:
        rows = self._db.query(
            "SELECT t.thread_id, t.title, t.created_at, t.updated_at,"
            " (SELECT count(*) FROM conversation_turns c WHERE c.thread_id = t.thread_id)"
            " FROM conversation_threads t ORDER BY t.updated_at DESC LIMIT ?",
            (max(1, min(limit, MAX_THREADS)),),
        )
        return [
            Thread(
                r[0],
                r[1],
                datetime.fromisoformat(r[2]),
                datetime.fromisoformat(r[3]),
                int(r[4]),
            )
            for r in rows
        ]

    def exists(self, thread_id: str) -> bool:
        return bool(
            self._db.query(
                "SELECT 1 FROM conversation_threads WHERE thread_id = ?", (thread_id,)
            )
        )

    def delete(self, thread_id: str) -> bool:
        return (
            self._db.execute(
                "DELETE FROM conversation_threads WHERE thread_id = ?", (thread_id,)
            )
            > 0
        )

    def clear(self, thread_id: str) -> None:
        with self._db.transaction() as conn:
            conn.execute(
                "DELETE FROM conversation_turns WHERE thread_id = ?", (thread_id,)
            )
            conn.execute(
                "DELETE FROM conversation_checkpoints WHERE thread_id = ?", (thread_id,)
            )

    def delete_all(self) -> int:
        return self._db.execute("DELETE FROM conversation_threads")

    # -------------------------------------------------------------- turns

    def add_turn(
        self,
        thread_id: str,
        role: Role,
        content: str,
        *,
        channel: Channel = "text",
        language: str | None = None,
    ) -> Turn | None:
        text = content.strip()
        if not text:
            return None
        if secret_like(text):
            text = NOT_SAVED["fa" if language == "fa" else "en"]
        text = text[:MAX_TURN_CHARS]
        self.ensure(thread_id, text if role == "owner" else None)
        now = self._clock()
        with self._db.transaction() as conn:
            cursor = conn.execute(
                "INSERT INTO conversation_turns"
                " (thread_id, role, channel, content, language, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (thread_id, role, channel, text, (language or None), now.isoformat()),
            )
            seq = int(cursor.lastrowid or 0)
            # A thread titled before its first owner words gets them now.
            if role == "owner":
                conn.execute(
                    "UPDATE conversation_threads SET title = ? WHERE thread_id = ?"
                    " AND title = 'New conversation'",
                    (title_from(text), thread_id),
                )
            conn.execute(
                "UPDATE conversation_threads SET updated_at = ? WHERE thread_id = ?",
                (now.isoformat(), thread_id),
            )
            conn.execute(
                "DELETE FROM conversation_turns WHERE thread_id = ? AND seq NOT IN"
                " (SELECT seq FROM conversation_turns WHERE thread_id = ?"
                "  ORDER BY seq DESC LIMIT ?)",
                (thread_id, thread_id, MAX_TURNS_PER_THREAD),
            )
            conn.execute(
                "DELETE FROM conversation_threads WHERE thread_id NOT IN"
                " (SELECT thread_id FROM conversation_threads"
                "  ORDER BY updated_at DESC LIMIT ?)",
                (MAX_THREADS,),
            )
        return Turn(seq, role, channel, text, language, now)

    def turns(self, thread_id: str, limit: int = 200) -> list[Turn]:
        rows = self._db.query(
            "SELECT seq, role, channel, content, language, created_at FROM ("
            " SELECT * FROM conversation_turns WHERE thread_id = ?"
            " ORDER BY seq DESC LIMIT ?) ORDER BY seq",
            (thread_id, max(1, limit)),
        )
        return [
            Turn(int(r[0]), r[1], r[2], r[3], r[4], datetime.fromisoformat(r[5]))
            for r in rows
        ]

    # -------------------------------------------------------- checkpoints

    def put_checkpoint(
        self,
        thread_id: str,
        summary: str,
        open_items: str,
        turn_count: int,
        reason: str,
    ) -> None:
        self._db.execute(
            "INSERT INTO conversation_checkpoints"
            " (thread_id, summary, open_items, turn_count, reason, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(thread_id) DO UPDATE SET"
            " summary = excluded.summary, open_items = excluded.open_items,"
            " turn_count = excluded.turn_count, reason = excluded.reason,"
            " updated_at = excluded.updated_at",
            (
                thread_id,
                summary[:2000],
                open_items[:1000],
                turn_count,
                reason[:40],
                self._clock().isoformat(),
            ),
        )

    def checkpoint(self, thread_id: str) -> Checkpoint | None:
        found = self.checkpoints(only=thread_id)
        return found[0] if found else None

    def checkpoints(
        self,
        *,
        exclude: str | None = None,
        only: str | None = None,
        within: timedelta | None = None,
        limit: int = 20,
    ) -> list[Checkpoint]:
        sql = (
            "SELECT c.thread_id, t.title, c.summary, c.open_items, c.turn_count,"
            " c.reason, t.updated_at FROM conversation_checkpoints c"
            " JOIN conversation_threads t ON t.thread_id = c.thread_id WHERE 1 = 1"
        )
        params: list[object] = []
        if exclude:
            sql += " AND c.thread_id != ?"
            params.append(exclude)
        if only:
            sql += " AND c.thread_id = ?"
            params.append(only)
        if within is not None:
            sql += " AND t.updated_at >= ?"
            params.append((self._clock() - within).isoformat())
        sql += " ORDER BY t.updated_at DESC LIMIT ?"
        params.append(max(1, limit))
        return [
            Checkpoint(
                r[0], r[1], r[2], r[3], int(r[4]), r[5], datetime.fromisoformat(r[6])
            )
            for r in self._db.query(sql, params)
        ]


__all__ = [
    "NOT_SAVED",
    "Checkpoint",
    "ConversationStore",
    "Thread",
    "Turn",
    "title_from",
    "valid_thread_id",
]
