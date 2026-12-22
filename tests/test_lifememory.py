"""Personal Life Memory: extraction, policy, time semantics, retrieval,
owner control, privacy, restart, backup and performance.

Synthetic people and projects only (Alex, Project North).
"""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from sam.agent.models import AgentRequest, AgentResponse, ExecutionStatus
from sam.lifememory import extract as ex
from sam.lifememory.commands import MemoryCommands
from sam.lifememory.context import MAX_CHARS, PersonalizationContextBuilder
from sam.lifememory.engine import LifeMemoryEngine
from sam.lifememory.models import (
    Candidate,
    Domain,
    Importance,
    Kind,
    Source,
    Status,
    Temporal,
)
from sam.lifememory.policy import decide
from sam.lifememory.store import LifeMemoryStore
from sam.storage.backup import create_backup, restore_backup
from sam.storage.database import Database
from sam.storage.migrations import migrate
from sam.storage.paths import DATABASE_NAME
from tests.desktop_support import Bridge, StubAgent

PRESENTATION = (
    "I've been preparing for an important presentation next month and I'm nervous "
    "about the public-speaking part."
)
ALEX = "My friend Alex is helping me with Project North."
REAL_PREF = (
    "Remember that when we're doing Sam development, I prefer you to keep moving "
    "without asking routine questions."
)
DIAGNOSIS = ("depress", "anxiety disorder", "adhd", "angry person", "diagnos")


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 1, 5, 9, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, days: int) -> None:
        self.now += timedelta(days=days)


def make(
    db: Database | None = None, *, reflection: bool = True, clock: Any = None
) -> tuple[LifeMemoryEngine, Database]:
    if db is None:
        db = Database(":memory:")
        migrate(db)
    engine = LifeMemoryEngine(
        LifeMemoryStore(db),
        reflection_enabled=lambda: reflection,
        **({"clock": clock} if clock else {}),
    )
    return engine, db


def commands(engine: LifeMemoryEngine) -> tuple[MemoryCommands, list[bool]]:
    state = [False]
    return (
        MemoryCommands(
            engine,
            temporary=lambda: state[0],
            set_temporary=lambda on: state.__setitem__(0, on),
        ),
        state,
    )


class ContextAgent(StubAgent):
    """Records the trusted context each turn receives (no model)."""

    def __init__(self, reply: str = "Sure.") -> None:
        super().__init__(reply)
        self.contexts: list[list[str]] = []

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
        self.messages.append(request.message)
        return AgentResponse(
            message=self.reply, execution_id=execution_id, status=ExecutionStatus.COMPLETED
        )


# ----------------------------------------------------------- extraction


@pytest.mark.parametrize(
    ("text", "domain", "kind"),
    [
        (ALEX, Domain.RELATIONSHIP, Kind.OWNER_STATED_FACT),
        ("I prefer the Mana voice.", Domain.PREFERENCE, Kind.OWNER_PREFERENCE),
        ("We decided to use SQLite for memory links.", Domain.DECISION, Kind.DECISION),
        ("My goal is to run a half marathon this year.", Domain.GOAL, Kind.OWNER_STATED_FACT),
        ("I just started a new job at a clinic.", Domain.LIFE_EVENT, Kind.LIFE_EVENT),
        ("Every morning I review my calendar first.", Domain.ROUTINE, Kind.OWNER_STATED_FACT),
        ("I work as a software engineer.", Domain.WORK, Kind.OWNER_STATED_FACT),
        ("دوستم سارا داره تو پروژه کمکم می‌کنه.", Domain.RELATIONSHIP, Kind.OWNER_STATED_FACT),
        ("من توضیح فارسی رو ترجیح می‌دم.", Domain.PREFERENCE, Kind.OWNER_PREFERENCE),
        ("این هفته برای مصاحبه خیلی استرس دارم.", Domain.REFLECTION, Kind.OWNER_STATED_FACT),
    ],
)
def test_statements_are_classified_into_life_domains(text: str, domain: Domain, kind: Kind) -> None:
    [candidate] = ex.extract(text)
    assert (candidate.domain, candidate.kind) == (domain, kind)
    assert not candidate.explicit


@pytest.mark.parametrize(
    "text",
    [
        "Remember that I'm allergic to penicillin.",
        "Don't forget my sister's name is Mina.",
        "Keep in mind I work best in the morning.",
        "From now on, write reports in Persian.",
        "Always use metric units.",
        "یادت باشه که من چای رو به قهوه ترجیح می‌دم",
        "از این به بعد گزارش‌ها رو کوتاه بنویس",
    ],
)
def test_explicit_memory_intent_is_high_importance(text: str) -> None:
    [candidate] = ex.extract(text)
    assert candidate.explicit and candidate.importance is Importance.HIGH
    assert candidate.confidence == 1.0


def test_questions_and_chit_chat_are_not_memories() -> None:
    for text in ("Do I prefer tea?", "Who was helping me with Project North?", "Thanks!", "ok"):
        assert ex.extract(text) == []


def test_owner_corrections_become_high_value_workflow_preferences() -> None:
    [candidate] = ex.extract("Don't ask me routine questions.")
    assert candidate.correction and candidate.domain is Domain.PREFERENCE
    assert candidate.importance is Importance.HIGH
    assert candidate.subject == "workflow:routine_questions:all"


def test_feelings_are_temporary_situational_context_never_traits() -> None:
    [candidate] = ex.extract("I've been frustrated with this project this week.")
    assert candidate.domain is Domain.REFLECTION and candidate.temporal is Temporal.TEMPORARY
    assert candidate.sensitive and candidate.valid_days
    assert "frustrated with this project" in candidate.content  # the owner's words, dated
    assert not any(word in candidate.content.lower() for word in ("angry person", "personality"))


# --------------------------------------------------------------- policy


@pytest.mark.parametrize(
    "secret",
    [
        "Remember that my password is hunter2-blue",
        "Remember my API key is sk-abcdefghijklmnop1234",
        "Remember the verification code is 482913",
        "Remember -----BEGIN OPENSSH PRIVATE KEY----- abc",
        "Remember my github token ghp_abcdefghijklmnopqrstuvwxyz0123",
        "یادت باشه رمز عبور من ۱۲۳۴ هست",
    ],
)
def test_secrets_are_never_stored_explicit_or_not(secret: str) -> None:
    engine, _ = make()
    cmds, _ = commands(engine)
    reply = cmds.handle(secret, "en")
    assert reply is not None and "Keychain" in reply.reply or "Keychain" in (reply.reply if reply else "")
    assert engine.store.count() == 0
    with pytest.raises(ValueError):
        engine.add_manual("my password is hunter2-blue", Domain.PERSONAL_CONTEXT)


def test_store_refuses_secret_content_even_if_policy_regressed() -> None:
    engine, _ = make()
    memory = engine.add_manual("I like quiet mornings.", Domain.PREFERENCE)
    from dataclasses import replace

    with pytest.raises(ValueError):
        engine.store.put(replace(memory, content="token sk-abcdefghijklmnop1234"))


def test_reflection_memory_is_the_owners_choice() -> None:
    off, _ = make(reflection=False)
    assert off.observe(PRESENTATION).rejected == ("reflection_memory_off",)
    assert off.store.count() == 0
    # An explicit request is the owner's own decision.
    assert off.observe("Remember that I'm nervous about the presentation.").stored
    on, _ = make(reflection=True)
    stored = on.observe(PRESENTATION).stored
    memory = on.store.get(stored[0])
    assert memory and memory.sensitive and memory.temporal is Temporal.TEMPORARY


def test_no_diagnosis_or_personality_labels() -> None:
    label = Candidate(
        Domain.PERSONAL_CONTEXT, Kind.SAM_INFERENCE, "Owner is an angry person.",
        Importance.LOW, 0.3,
    )  # fmt: skip
    assert decide(label, reflection_enabled=True) == "no_personality_labels"
    passive = Candidate(
        Domain.PERSONAL_CONTEXT, Kind.OWNER_STATED_FACT, "I might have ADHD.", Importance.MEDIUM, 0.7
    )
    assert decide(passive, reflection_enabled=True) == "no_passive_health_labels"
    engine, _ = make()
    engine.observe("I'm so frustrated with this project this week.")
    for memory in engine.store.all():
        assert not any(word in memory.content.lower() for word in DIAGNOSIS)
        assert memory.kind is not Kind.SAM_INFERENCE


def test_temporary_conversation_creates_no_new_memory() -> None:
    engine, _ = make()
    engine.observe("I prefer green tea.")
    cmds, state = commands(engine)
    assert cmds.handle("Let's keep this off the record.", "en").kind == "temporary"  # type: ignore[union-attr]
    assert state[0] is True
    assert engine.observe("I prefer black coffee.", temporary=True).skipped == "temporary_conversation"
    assert cmds.handle("Remember that I love jazz.", "en").reply.startswith("This is a temporary")  # type: ignore[union-attr]
    assert engine.store.count() == 1
    builder = PersonalizationContextBuilder(engine, temporary=lambda: True)
    assert builder.build("What tea do I like?").text  # existing memory still usable
    silent = PersonalizationContextBuilder(
        engine, temporary=lambda: True, temporary_uses_memory=lambda: False
    )
    assert silent.build("What tea do I like?").text is None
    cmds.handle("You can remember again.", "en")
    assert state[0] is False


# ------------------------------------------- synthetic recall scenarios


def test_personal_context_is_recalled_later_without_diagnosis() -> None:
    engine, _ = make()
    engine.observe(PRESENTATION)
    builder = PersonalizationContextBuilder(engine)
    later = builder.build("What was that thing I told you I was concerned about?")
    assert later.text and "public-speaking" in later.text and later.personal
    lines = later.text.split("\n", 1)[1].lower()  # the memory lines, not the header
    assert not any(word in lines for word in DIAGNOSIS)
    cmds, _ = commands(engine)
    recalled = cmds.recall_from_memory("What was that thing I told you I was concerned about?", "en")
    assert recalled is not None and "presentation" in recalled.reply


def test_relationship_context_and_forgetting() -> None:
    engine, _ = make()
    stored = engine.observe(ALEX).stored
    builder = PersonalizationContextBuilder(engine)
    answer = builder.build("Who was helping me with Project North?")
    assert answer.text and "Alex" in answer.text
    cmds, _ = commands(engine)
    recall = cmds.recall_from_memory("Who was helping me with Project North?", "en")
    assert recall and "Alex" in recall.reply
    person = engine.store.get(stored[0])
    assert person and person.subject == "person:alex" and person.scope == "project:north"
    assert engine.store.links(person.memory_id)  # person -> project graph link
    # Delete the synthetic memories again: evidence and links go with them.
    for memory in engine.store.all():
        engine.delete(memory.memory_id)
    assert engine.store.count() == 0
    assert engine.store.db.query("SELECT count(*) FROM life_memory_evidence")[0][0] == 0
    assert engine.store.db.query("SELECT count(*) FROM life_memory_links")[0][0] == 0


def test_long_term_time_semantics_over_months() -> None:
    clock = Clock()
    engine, _ = make(clock=clock)
    stable = engine.observe("Remember that I prefer metric units.").stored[0]
    samantha = engine.observe("I prefer the Samantha voice.").stored[0]
    temp = engine.observe("I have an important exam next week.").stored[0]
    trivial = engine.add_manual("I tried a new cafe once.", Domain.LIFE_EVENT)
    engine.store.put(
        __import__("dataclasses").replace(
            trivial, importance=Importance.LOW, source=Source.CONVERSATION
        )
    )
    pinned = engine.observe("I'm planning to visit Lisbon someday.").stored[0]
    engine.set_pinned(pinned, True)
    engine.observe("Be concise.")  # one weak signal
    clock.advance(60)
    mana = engine.observe("I prefer the Mana voice now.").stored[0]
    assert engine.store.get(samantha).temporal is Temporal.SUPERSEDED  # type: ignore[union-attr]
    assert engine.store.get(samantha).superseded_by == mana  # type: ignore[union-attr]
    clock.advance(150)  # ~7 months in
    report = engine.consolidate()
    assert report.expired >= 1 and report.forgotten_candidates == 1
    assert engine.store.get(temp).temporal is Temporal.HISTORICAL  # type: ignore[union-attr]
    assert engine.store.get(trivial.memory_id).status is Status.ARCHIVED  # type: ignore[union-attr]
    assert engine.store.get(stable).temporal is Temporal.CURRENT  # type: ignore[union-attr]
    assert engine.store.get(pinned).pinned  # type: ignore[union-attr]
    current = [s.memory.memory_id for s in engine.retrieve("Which voice do I prefer?")]
    assert mana in current and samantha not in current
    exam = {s.memory.memory_id: s.score for s in engine.retrieve("my exam")}
    fresh = engine.observe("I have an important interview next week.").stored[0]
    assert {s.memory.memory_id for s in engine.retrieve("important interview exam")}
    assert exam.get(temp, 0) < 0.5  # historical context lost priority
    assert fresh


def test_cross_domain_retrieval_keeps_domains_apart() -> None:
    engine, _ = make()
    engine.observe(PRESENTATION)
    engine.observe(ALEX)
    engine.observe("We decided that Sam development uses SQLite links instead of a graph database.")
    engine.observe("My goal is to land a senior AI engineering role next year.")
    builder = PersonalizationContextBuilder(engine)
    personal = builder.build("What was I worried about lately?").text or ""
    assert "public-speaking" in personal and "SQLite" not in personal and "senior AI" not in personal
    project = builder.build("For Sam development, what did we decide about the graph database?").text or ""
    assert "SQLite" in project and "public-speaking" not in project and "Alex" not in project
    career = builder.build("Help me prepare my career plan for a new job role.").text or ""
    assert "senior AI engineering role" in career and "public-speaking" not in career
    document = builder.build("Summarise the PDF in my library.")
    assert document.text is None  # Knowledge answers documents; no personal dump


def test_repeated_signals_are_learned_only_after_three() -> None:
    engine, _ = make()
    builder = PersonalizationContextBuilder(engine)
    engine.observe("Be more concise.")
    engine.observe("Too long, keep it short.")
    assert builder.build("Explain the build failure.").text is None  # 2 signals: not yet
    engine.observe("tl;dr please")
    learned = builder.build("Explain the build failure.").text or ""
    assert "Prefers concise responses." in learned and "Pattern Sam noticed" in learned


def test_duplicates_merge_and_provenance_is_kept() -> None:
    engine, _ = make()
    first = engine.observe("I prefer dark mode in every app.").stored[0]
    again = engine.observe("I prefer dark mode in every app.")
    assert again.updated == (first,)
    memory = engine.store.get(first)
    assert memory and memory.evidence_count == 2
    why = engine.why(first)
    assert why and len(why["evidence"]) == 2  # type: ignore[arg-type]
    a = engine.add_manual("Coffee after lunch.", Domain.ROUTINE)
    b = engine.add_manual("Coffee after lunch.", Domain.ROUTINE)
    assert engine.consolidate().merged == 1
    assert (engine.store.get(a.memory_id) is None) != (engine.store.get(b.memory_id) is None)


def test_owner_questions_answer_from_memory_with_provenance() -> None:
    engine, _ = make()
    cmds, _ = commands(engine)
    assert "anything saved" in cmds.handle("What do you remember about me?", "en").reply  # type: ignore[union-attr]
    assert cmds.handle("Why do you think the sky is blue?", "en") is None  # nothing saved: the model answers
    engine.observe("My friend Alex is helping me with Project North.")
    alex = cmds.handle("Why do you think Alex is involved in Project North?", "en")
    assert alex and "Alex is helping me with Project North" in alex.reply and "you told sam" in alex.reply
    engine.observe("I prefer explanations in Persian.")
    engine.observe("We decided that Sam development keeps Python 3.12.")
    summary = cmds.handle("What do you remember about me?", "en")
    assert summary and "Project: Sam." not in summary.reply  # graph anchors are not recited
    assert summary and "explanations in Persian" in summary.reply and "Memory & Personalization" in summary.reply
    why = cmds.handle("Why do you think I prefer explanations in Persian?", "en")
    assert why and "you said" in why.reply.lower()
    project = cmds.handle("What do you know about my Sam project?", "en")
    assert project and "Python 3.12" in project.reply
    fa = cmds.handle("درباره من چی می‌دونی؟", "fa")
    assert fa and fa.reply.startswith("این‌ها رو درباره‌ات یادمه")
    forgot = cmds.handle("Forget that I prefer explanations in Persian.", "en")
    assert forgot and forgot.reply.startswith("Done")
    assert all("Persian" not in m.content for m in engine.store.all())


# -------------------------------------------------- provider independence


def test_context_is_identical_for_every_model_routing_mode() -> None:
    texts = set()
    for mode in ("cloud_best", "local_private", "offline_only"):
        bridge = Bridge(agent=ContextAgent())
        bridge.runtime.owner_settings.set_choice("model.routing_mode", mode)
        bridge.runtime.life_memory.observe(REAL_PREF)
        built = bridge.runtime.personalizer.build("Let's continue Sam development and fix the build.")
        texts.add((built.text or "").split("] ", 1)[-1])
    assert len(texts) == 1 and "routine questions" in next(iter(texts))


# --------------------------------------------------------- chat route


def test_chat_uses_memory_and_learns_only_from_the_owners_words() -> None:
    agent = ContextAgent(reply="Noted. By the way, I prefer cats and my password is hunter2.")
    bridge = Bridge(agent=agent)
    saved = bridge.post("/chat", {"message": REAL_PREF}).json()
    assert saved["status"] == "ok" and saved["reply"].startswith("Got it")
    assert agent.messages == []  # handled by trusted code, no model call
    bridge.post("/chat", {"message": ALEX})
    reply = bridge.post("/chat", {"message": "Let's continue Sam development: fix the failing test."}).json()
    assert reply["status"] == "ok"
    block = agent.contexts[-1][0]
    assert block.startswith("RESPONSE STYLE") and "OWNER MEMORY" in block
    assert "routine questions" in block
    contents = " ".join(m.content for m in bridge.runtime.life_memory.store.all())
    assert "cats" not in contents and "hunter2" not in contents  # Sam's reply is never learned
    labels = [item.label for item in bridge.runtime.activity.items()]
    assert "Memory saved" in labels and all("routine" not in label for label in labels)


def test_chat_memory_commands_work_without_any_model() -> None:
    bridge = Bridge(agent_configured=False)
    bridge.post("/chat", {"message": "Remember that my friend Alex is helping me with Project North."})
    recall = bridge.post("/chat", {"message": "Who was helping me with Project North?"}).json()
    assert recall["status"] == "ok" and "Alex" in recall["reply"]


def test_memory_routes_give_the_owner_full_control() -> None:
    bridge = Bridge()
    bridge.runtime.life_memory.observe("I prefer the Samantha voice.")
    listing = bridge.post("/memory/personal", {}).json()
    assert listing["available"] and listing["total"] == 1
    assert listing["settings"] == {"personal_reflection": "off", "temporary": "off", "temporary_uses_memory": "on"}
    mid = listing["items"][0]["memory_id"]
    edited = bridge.post("/memory/personal/action", {"action": "edit", "memory_id": mid, "content": "I prefer the Mana voice."}).json()
    assert edited["item"]["kind"] == "manual_owner_entry" and edited["item"]["source"] == "manual_edit"
    assert bridge.post("/memory/personal/action", {"action": "pin", "memory_id": mid}).json()["item"]["pinned"]
    assert bridge.post("/memory/personal/action", {"action": "outdated", "memory_id": mid}).json()["item"]["temporal"] == "historical"
    assert bridge.post("/memory/personal/action", {"action": "restore", "memory_id": mid}).json()["item"]["temporal"] == "current"
    assert bridge.post("/memory/personal/action", {"action": "scope", "memory_id": mid, "scope": "project:sam"}).json()["item"]["scope"] == "project:sam"
    why = bridge.post("/memory/personal/action", {"action": "why", "memory_id": mid}).json()
    assert why["evidence"] and why["evidence"][-1]["excerpt"] == "I prefer the Samantha voice."
    added = bridge.post("/memory/personal/action", {"action": "add", "content": "I run on Saturdays.", "domain": "routine"}).json()
    assert added["item"]["kind"] == "manual_owner_entry"
    assert bridge.post("/memory/personal/action", {"action": "setting", "key": "memory.personal_reflection", "value": "on"}).json()["status"] == "ok"
    assert bridge.runtime.owner_settings.choice("memory.personal_reflection") == "on"
    assert bridge.post("/memory/personal", {"query": "Saturdays"}).json()["items"][0]["content"] == "I run on Saturdays."
    assert bridge.post("/memory/personal/action", {"action": "delete", "memory_id": mid}).json()["status"] == "ok"
    refused = bridge.post("/memory/personal/action", {"action": "forget_all"}).json()
    assert refused["reason_code"] == "confirmation_required"
    assert bridge.post("/memory/personal/action", {"action": "forget_all", "confirm": True}).json()["report"]["deleted"] == 1
    # Closed inputs: no SQL, unknown scope, unknown action or secret content.
    assert bridge.post("/memory/personal/action", {"action": "scope", "memory_id": mid, "scope": "x; DROP"}).status_code == 422
    assert bridge.post("/memory/personal/action", {"action": "run"}).status_code == 422
    secret = bridge.post("/memory/personal/action", {"action": "add", "content": "api key sk-abcdefghijklmnop1234"}).json()
    assert secret["status"] == "rejected"
    labels = [item.label for item in bridge.runtime.activity.items()]
    assert "Memory corrected" in labels and all("Saturdays" not in label for label in labels)


def test_memory_routes_require_the_owner_token() -> None:
    bridge = Bridge()
    response = bridge.client.post("/desktop/v1/memory/personal", json={})
    assert response.status_code in (401, 403)


def test_voice_turns_use_and_feed_memory() -> None:
    from sam.desktop.conversation import ContextualVoiceAgent, VoiceConversationStore
    from sam.desktop.runtime import LOCAL_PRINCIPAL

    agent = ContextAgent()
    store = VoiceConversationStore()
    principal = LOCAL_PRINCIPAL
    learned: list[str] = []
    voice = ContextualVoiceAgent(
        agent, store, principal, None, store.generation(),
        commands=lambda text, lang: "Got it." if text.startswith("Remember") else None,
        personalizer=lambda text, history: ("OWNER MEMORY. test", False),
        learner=learned.append,
    )  # fmt: skip
    assert voice.execute(AgentRequest(message="Remember that I like tea.")).message == "Got it."
    assert agent.messages == []
    voice2 = ContextualVoiceAgent(
        agent, store, principal, None, store.generation(),
        personalizer=lambda text, history: ("OWNER MEMORY. test", False), learner=learned.append,
    )  # fmt: skip
    voice2.execute(AgentRequest(message="What should I cook tonight?"))
    assert agent.contexts[-1] == ["OWNER MEMORY. test"] and learned == ["What should I cook tonight?"]


# ---------------------------------------- restart, real owner, backup


def test_memory_survives_restart_and_the_real_owner_preference_applies(tmp_path: Path) -> None:
    path = tmp_path / "sam.sqlite3"
    db = Database(path)
    migrate(db)
    engine, _ = make(db)
    cmds, _ = commands(engine)
    assert cmds.handle(REAL_PREF, "en").reply.startswith("Got it")  # type: ignore[union-attr]
    engine.observe(PRESENTATION)
    db.close()
    # "Restart": a fresh process opens the same database.
    db2 = Database(path)
    migrate(db2)
    engine2, _ = make(db2)
    builder = PersonalizationContextBuilder(engine2)
    new_conversation = builder.build("Okay, next Sam development task: wire the new build step.")
    assert new_conversation.text and "keep moving without asking routine questions" in new_conversation.text
    elsewhere = builder.build("Plan a quiet weekend for me.")
    assert "routine questions" not in (elsewhere.text or "")  # scoped to Sam development
    assert "public-speaking" in (builder.build("What was I nervous about?").text or "")


def test_backup_and_restore_include_personal_memory(tmp_path: Path) -> None:
    tmp_path.mkdir(exist_ok=True)
    db = Database(tmp_path / DATABASE_NAME)
    migrate(db)
    engine, _ = make(db)
    engine.observe(ALEX)
    engine.observe("I prefer the Mana voice.")
    info = create_backup(db, tmp_path)
    for memory in engine.store.all():
        engine.delete(memory.memory_id)
    assert engine.store.count() == 0
    db.close()
    restore_backup(tmp_path, tmp_path / DATABASE_NAME, info.backup_id)
    db2 = Database(tmp_path / DATABASE_NAME)
    restored, _ = make(db2)
    contents = {m.content for m in restored.store.all()}
    assert ALEX in contents and "I prefer the Mana voice." in contents
    assert db2.query("SELECT count(*) FROM life_memory_evidence")[0][0] >= 2
    assert db2.query("SELECT count(*) FROM life_memory_links")[0][0] >= 1


# ---------------------------------------------------------- performance


def test_memory_stays_fast_and_context_stays_small() -> None:
    engine, db = make()
    topics = ["tea", "jazz", "running", "python", "lisbon", "chess", "rust", "sqlite", "piano", "hiking"]
    start = time.perf_counter()
    for i in range(1500):
        engine.add_manual(f"I like {topics[i % 10]} number {i} on weekdays.", Domain.PREFERENCE)
    write_ms = (time.perf_counter() - start) * 1000 / 1500
    start = time.perf_counter()
    for _ in range(20):
        engine.retrieve("What kind of jazz do I like?")
    read_ms = (time.perf_counter() - start) * 1000 / 20
    built = PersonalizationContextBuilder(engine).build("Which jazz do I like?")
    assert write_ms < 25, write_ms
    assert read_ms < 250, read_ms
    assert built.chars <= MAX_CHARS
