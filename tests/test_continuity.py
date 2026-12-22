"""Conversation continuity: one continuous Sam across New Chat, sleep and
restart; concise-by-default response style. Synthetic content only."""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sam.agent.models import AgentRequest, AgentResponse, ExecutionStatus, MessageRole
from sam.continuity import checkpoint as cp
from sam.continuity import style as st
from sam.continuity.context import ContinuityContextBuilder
from sam.continuity.store import NOT_SAVED, ConversationStore, Turn
from sam.lifememory.context import PersonalizationContextBuilder
from sam.lifememory.engine import LifeMemoryEngine
from sam.lifememory.store import LifeMemoryStore
from sam.storage.database import Database
from sam.storage.migrations import migrate
from tests.desktop_support import Bridge, StubAgent

A = "a" * 32
B = "b" * 32
C = "c" * 32
SPOTIFY = (
    "We're currently fixing Spotify and mouse control. Remember that the biggest "
    "problem is that Sam can open Spotify but can't operate it."
)
SHORT = "Remember that I want short answers unless I ask for details."


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 3, 2, 9, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kw: float) -> None:
        self.now += timedelta(**kw)


class HistoryAgent(StubAgent):
    """Records the trusted context AND history each turn receives."""

    def __init__(self, reply: str = "Sure.") -> None:
        super().__init__(reply)
        self.contexts: list[list[str]] = []
        self.histories: list[list[Any]] = []

    def execute(  # type: ignore[override]
        self,
        request: AgentRequest,
        execution_id: str = "direct",
        *,
        response_language: str | None = None,
        context: Any = (),
        history: Any = (),
    ) -> AgentResponse:
        self.contexts.append(list(context))
        self.histories.append(list(history))
        self.messages.append(request.message)
        return AgentResponse(
            message=self.reply, execution_id=execution_id, status=ExecutionStatus.COMPLETED
        )


def build(
    db: Database | None = None,
    *,
    clock: Any = None,
    settings: dict[str, str] | None = None,
) -> tuple[ContinuityContextBuilder, Database, dict[str, str]]:
    if db is None:
        db = Database(":memory:")
        migrate(db)
    values = settings if settings is not None else {}
    kw = {"clock": clock} if clock else {}
    engine = LifeMemoryEngine(
        LifeMemoryStore(db),
        reflection_enabled=lambda: values.get("memory.personal_reflection") == "on",
        **kw,
    )
    personal = PersonalizationContextBuilder(engine)
    return (
        ContinuityContextBuilder(
            ConversationStore(db, **kw), setting=values.get, personalizer=personal, **kw
        ),
        db,
        values,
    )


# ---------------------------------------------------------- checkpoints


def test_checkpoint_keeps_problems_decisions_and_open_items() -> None:
    now = datetime(2026, 3, 2, tzinfo=UTC)
    turns = [
        Turn(1, "owner", "text", SPOTIFY, "en", now),
        Turn(2, "sam", "text", "Got it. I'll focus on playback control next.", "en", now),
        Turn(3, "owner", "text", "Thanks!", "en", now),
        Turn(4, "owner", "text", "We decided to verify playback state, not exit codes.", "en", now),
    ]
    built = cp.build(turns, reflection_enabled=False)
    assert built is not None
    assert "can't operate it" in built.summary and "decided to verify playback" in built.summary
    assert "Thanks" not in built.summary
    assert "Sam said: Got it" not in built.open_items and "I'll focus on playback" in built.open_items


def test_feelings_need_personal_reflection_and_secrets_never_appear() -> None:
    now = datetime(2026, 3, 2, tzinfo=UTC)
    turns = [
        Turn(1, "owner", "text", "I'm really nervous about the interview tomorrow.", "en", now),
        Turn(2, "owner", "text", "The deploy problem is still blocking us.", "en", now),
        Turn(3, "owner", "text", "My password is hunter2-blue-77 for the main server.", "en", now),
    ]
    off = cp.build(turns, reflection_enabled=False)
    on = cp.build(turns, reflection_enabled=True)
    assert off and on
    assert "nervous" not in off.summary and "nervous" in on.summary
    assert "hunter2" not in off.summary + off.open_items + on.summary + on.open_items
    assert "deploy problem" in off.summary


def test_secret_turns_are_never_stored() -> None:
    builder, db, _ = build()
    builder.record(A, "My API key is sk-ant-api03-abcdefghijklmnopqrstuvwxyz0123456789", "Ok.")
    stored = [t.content for t in builder.store.turns(A)]
    assert stored[0] == NOT_SAVED["en"] and "sk-ant" not in str(db.query("SELECT * FROM conversation_turns"))


def test_temporary_conversation_stores_nothing() -> None:
    builder, _, values = build()
    values["memory.temporary"] = "on"
    assert builder.record(A, "We're fixing the build script today.", "Ok.") is False
    assert builder.store.threads() == []


# ------------------------------------------------- the spec's scenarios


def test_new_chat_remembers_the_main_problem() -> None:
    """#7: conversation A, then a NEW CHAT asks what we were fixing."""

    agent = HistoryAgent(reply="Got it.")
    bridge = Bridge(agent=agent)
    first = bridge.post("/chat", {"message": SPOTIFY, "thread_id": A}).json()
    assert first["status"] == "ok"
    new = bridge.post("/conversations", {"action": "new", "thread_id": A}).json()
    thread_b = new["thread_id"]
    assert new["status"] == "ok" and thread_b != A
    bridge.post("/chat", {"message": "What was the main problem we were fixing?", "thread_id": thread_b})
    block = agent.contexts[-1][0]
    assert "CONTINUITY" in block and "can't operate it" in block
    assert agent.histories[-1] == []  # a new thread: no transcript replay, just context


def test_working_context_is_the_threads_own_turns() -> None:
    agent = HistoryAgent(reply="Noted.")
    bridge = Bridge(agent=agent)
    bridge.post("/chat", {"message": "Let's plan the garden layout for spring.", "thread_id": A})
    bridge.post("/chat", {"message": "Add tomatoes near the fence.", "thread_id": A})
    history = agent.histories[-1]
    assert [m.role for m in history] == [MessageRole.USER, MessageRole.ASSISTANT]
    assert history[0].content.startswith("Let's plan the garden")


def test_restart_keeps_preferences_and_context(tmp_path: Path) -> None:
    """#8: remember a preference, quit, restart, new chat: it still applies."""

    path = tmp_path / "sam.sqlite3"
    db = Database(path)
    migrate(db)
    builder, _, _ = build(db)
    engine = builder._personalizer._engine  # type: ignore[union-attr]
    engine.observe(SHORT)
    builder.record(A, SPOTIFY, "Got it.")
    db.close()
    db2 = Database(path)  # a fresh process opens the same database
    migrate(db2)
    builder2, _, _ = build(db2)
    ctx = builder2.build("What response style do I prefer?", thread_id=C)
    assert ctx.text and "short answers" in ctx.text
    normal = builder2.build("How do I boil an egg?", thread_id=C)
    assert normal.text and normal.text.startswith("RESPONSE STYLE") and "1-4 short sentences" in normal.text
    recall = builder2.build("What was the main problem we were fixing before?", thread_id=C)
    assert recall.text and "can't operate it" in recall.text


def test_sleep_and_wake_restore_the_same_thread() -> None:
    """#6: sleep ends only the voice session; on wake the thread's earlier
    turns come back as context (the voice store itself starts empty)."""

    builder, _, _ = build()
    builder.record(A, "We're comparing two flats: the one in Leith and the one in Morningside.", "Sounds good.", channel="voice")
    builder.checkpoint(A, "sleep")
    woke = builder.build("Which one had the bigger kitchen?", thread_id=A, earlier_turns=True)
    assert woke.text and "Leith" in woke.text and "Earlier in this same conversation" in woke.text


def test_personal_continuity_follows_the_reflection_setting() -> None:
    """#9: a personal situation is recalled later when the owner allows it."""

    builder, _, values = build()
    values["memory.personal_reflection"] = "on"
    builder.record(A, "My sister is moving abroad next month and I'm sad about it.", "That's a big change.")
    later = builder.build("Do you remember what I told you about that situation?", thread_id=B)
    assert later.text and "sister is moving abroad" in later.text and later.personal
    for word in ("depress", "diagnos", "disorder"):
        assert word not in later.text.lower()


def test_relevance_and_size_limits() -> None:
    clock = Clock()
    builder, _, _ = build(clock=clock)
    for i in range(30):
        thread = f"{i:032x}"
        builder.record(thread, f"We need to fix the invoice export bug number {i} for the client.", "Ok.")
        clock.advance(hours=2)
    builder.record(B, "I'm planning a hiking trip to the Cairngorms in June.", "Nice.")
    clock.advance(hours=1)
    ctx = builder.build("What was the hiking plan again?", thread_id=C)
    assert ctx.text and "Cairngorms" in ctx.text and len(ctx.episodes) <= 4
    assert ctx.chars <= 7000


def test_old_conversations_fade_out() -> None:
    clock = Clock()
    builder, _, _ = build(clock=clock)
    builder.record(A, "We need to fix the invoice export bug for the client.", "Ok.")
    clock.advance(days=45)
    ctx = builder.build("Hello there", thread_id=B)
    assert ctx.text is not None and "CONTINUITY" not in ctx.text


# ---------------------------------------------------- response style


def test_concise_by_default_and_detail_on_request() -> None:
    assert st.instruction(None, "Open Spotify") == st.CONCISE
    assert st.instruction("concise", "Explain how this works in detail") == st.DETAILED_TURN
    assert st.instruction("concise", "Why?") == st.DETAILED_TURN
    assert st.instruction("concise", "چرا این کار نکرد؟") == st.DETAILED_TURN
    assert st.instruction("balanced", "What's the weather like?") == st.BALANCED
    assert st.wants_detail("Give me the full report") and not st.wants_detail("Pause.")


def test_owner_can_change_the_default_style() -> None:
    agent = HistoryAgent()
    bridge = Bridge(agent=agent)
    assert bridge.post("/conversations", {"action": "style", "value": "detailed"}).json()["response_style"] == "detailed"
    bridge.post("/chat", {"message": "Tell me about tides."})
    assert agent.contexts[-1][0].startswith(st.DETAILED_TURN)
    assert bridge.post("/conversations", {"action": "style", "value": "loud"}).status_code == 422


# ------------------------------------------------------------- routes


def test_history_route_lists_opens_and_deletes_threads() -> None:
    bridge = Bridge(agent=HistoryAgent(reply="Okay."))
    bridge.post("/chat", {"message": "Let's plan the garden layout for spring.", "thread_id": A})
    listed = bridge.post("/conversations", {"action": "list"}).json()
    assert [t["thread_id"] for t in listed["threads"]] == [A]
    opened = bridge.post("/conversations", {"action": "get", "thread_id": A}).json()
    assert [t["role"] for t in opened["turns"]] == ["owner", "sam"] and opened["checkpoint"]
    assert bridge.post("/conversations", {"action": "delete", "thread_id": A}).json()["status"] == "ok"
    assert bridge.post("/conversations", {"action": "list"}).json()["threads"] == []
    labels = [i.label for i in bridge.runtime.activity.items()]
    assert "Conversation deleted" in labels and all("garden" not in label for label in labels)


def test_history_route_is_closed_and_owner_only() -> None:
    bridge = Bridge(agent=HistoryAgent())
    assert bridge.post("/conversations", {"action": "get", "thread_id": "../etc"}).status_code == 422
    assert bridge.post("/conversations", {"action": "drop_table"}).status_code == 422
    assert bridge.post("/conversations", {"action": "list", "sql": "x"}).status_code == 422
    assert bridge.post("/chat", {"message": "hi", "thread_id": "nope"}).status_code == 422
    unauth = bridge.client.post("/desktop/v1/conversations", json={"action": "list"})
    assert unauth.status_code in (401, 403)


def test_memory_commands_and_app_replies_are_part_of_the_thread() -> None:
    agent = HistoryAgent()
    bridge = Bridge(agent=agent)
    bridge.post("/chat", {"message": SHORT, "thread_id": A})
    turns = bridge.runtime.conversations.turns(A)
    assert [t.role for t in turns] == ["owner", "sam"] and turns[1].content.startswith("Got it")


def test_continuity_is_fast() -> None:
    clock = Clock()
    builder, db, _ = build(clock=clock)
    start = time.perf_counter()
    for i in range(200):
        builder.record(f"{i:032x}", f"We discussed topic {i} and need to finish part {i}.", "Ok, noted.")
        clock.advance(minutes=5)
    write_ms = (time.perf_counter() - start) * 1000 / 200
    start = time.perf_counter()
    for _ in range(20):
        builder.build("What did we need to finish?", thread_id=C)
    read_ms = (time.perf_counter() - start) * 1000 / 20
    assert write_ms < 40, write_ms
    assert read_ms < 150, read_ms


def test_voice_turns_fit_the_context_limit_and_join_the_thread() -> None:
    """Voice style + continuity/Memory + Knowledge + the app note must stay
    within AgentCore's three trusted context parts (previously four)."""

    from sam.agent.core import MAX_CONTEXT_PARTS
    from sam.apps.agent import AppCommandAgent
    from sam.desktop.conversation import ContextualVoiceAgent, VoiceConversationStore
    from sam.desktop.runtime import LOCAL_PRINCIPAL
    from sam.knowledge.grounding import Grounding

    inner = HistoryAgent(reply="Leith had the bigger kitchen.")

    class NoApps:
        def handle(self, *_: Any) -> None:
            return None

    agent = AppCommandAgent(inner, NoApps())
    store = VoiceConversationStore(background_expiry=False)
    recorded: list[tuple[str, str]] = []
    voice = ContextualVoiceAgent(
        agent, store, LOCAL_PRINCIPAL, None, store.generation(),
        style="VOICE STYLE",
        grounder=lambda q: Grounding("KNOWLEDGE passages", (), "allow"),
        personalizer=lambda text, history: ("RESPONSE STYLE ... CONTINUITY ...", True),
        recorder=lambda text, reply, lang: recorded.append((text, reply)),
    )  # fmt: skip
    voice.execute(AgentRequest(message="Which flat had the bigger kitchen?"))
    parts = inner.contexts[-1]
    assert len(parts) <= MAX_CONTEXT_PARTS
    assert parts[0].startswith("VOICE STYLE") and "CONTINUITY" in parts[0]
    assert recorded == [("Which flat had the bigger kitchen?", "Leith had the bigger kitchen.")]
