"""Owner-only routes for Readable History threads and continuity.

History (the transcript) and continuity (checkpoints) are Sam's own local
records on this Mac. The owner's UI lists, opens, starts, clears and deletes
threads; a model has no route or handle here. A New Chat starts a new thread
and checkpoints the previous one: it never resets Sam's memory. Activity
entries are content-free.
"""

from __future__ import annotations

import secrets
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from sam.desktop.runtime import DesktopRuntime
from sam.desktop.security import owner_bridge_runtime

router = APIRouter(prefix="/desktop/v1", tags=["desktop-conversations"])
_owner_runtime = Depends(owner_bridge_runtime)

_ID = r"^[0-9a-f]{32}$"


class ConversationsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["list", "get", "new", "clear", "delete", "style"] = "list"
    thread_id: str | None = Field(default=None, pattern=_ID)
    # "style" only: the owner's default response length.
    value: Literal["concise", "balanced", "detailed"] | None = None


class ThreadOut(BaseModel):
    thread_id: str
    title: str
    updated_at: str
    turn_count: int


class TurnOut(BaseModel):
    role: Literal["owner", "sam"]
    channel: Literal["text", "voice"]
    content: str
    language: str | None
    created_at: str


class ConversationsResponse(BaseModel):
    status: str
    reason_code: str | None = None
    threads: list[ThreadOut] = Field(default_factory=list)
    thread_id: str | None = None
    turns: list[TurnOut] = Field(default_factory=list)
    checkpoint: str | None = None
    response_style: str = "concise"


def _style(runtime: DesktopRuntime) -> str:
    return runtime.owner_settings.choice("response.style") or "concise"


@router.post("/conversations", response_model=ConversationsResponse)
def conversations(
    payload: ConversationsRequest, runtime: DesktopRuntime = _owner_runtime
) -> ConversationsResponse:
    store = getattr(runtime, "conversations", None)
    continuity = getattr(runtime, "continuity", None)
    if store is None or continuity is None:
        return ConversationsResponse(
            status="not_available", reason_code="not_available"
        )
    action = payload.action
    if action == "style":
        if payload.value is None:
            return ConversationsResponse(status="rejected", reason_code="invalid")
        runtime.owner_settings.set_choice("response.style", payload.value)
        runtime.activity.add("settings", "Response style changed", "completed")
        return ConversationsResponse(status="ok", response_style=payload.value)
    if action == "new":
        # New thread, same Sam: the previous thread is checkpointed so its
        # context stays available to the next conversation.
        if payload.thread_id and store.exists(payload.thread_id):
            continuity.checkpoint(payload.thread_id, "new_chat")
        thread_id = secrets.token_hex(16)
        return ConversationsResponse(
            status="ok", thread_id=thread_id, response_style=_style(runtime)
        )
    if action in ("get", "clear", "delete") and payload.thread_id is None:
        return ConversationsResponse(status="rejected", reason_code="invalid")
    if action == "clear":
        store.clear(payload.thread_id or "")
        runtime.activity.add("history", "Conversation cleared", "completed")
        return ConversationsResponse(status="ok", thread_id=payload.thread_id)
    if action == "delete":
        store.delete(payload.thread_id or "")
        runtime.activity.add("history", "Conversation deleted", "completed")
        return ConversationsResponse(status="ok")
    threads = [
        ThreadOut(
            thread_id=t.thread_id,
            title=t.title,
            updated_at=t.updated_at.isoformat(),
            turn_count=t.turn_count,
        )
        for t in store.threads(limit=50)
    ]
    if action == "list":
        return ConversationsResponse(
            status="ok", threads=threads, response_style=_style(runtime)
        )
    thread_id = payload.thread_id or ""
    point = store.checkpoint(thread_id)
    return ConversationsResponse(
        status="ok",
        threads=threads,
        thread_id=thread_id,
        turns=[
            TurnOut(
                role=t.role,
                channel=t.channel,
                content=t.content,
                language=t.language,
                created_at=t.created_at.isoformat(),
            )
            for t in store.turns(thread_id, limit=200)
        ],
        checkpoint=point.summary if point else None,
        response_style=_style(runtime),
    )


__all__ = ["router"]
