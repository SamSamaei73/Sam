"""Language lock: Sam converses in English and Persian only, by default.

Covers the reported regression (a Persian conversation switching to Turkish
after a short, noisy utterance) and the owner's test matrix. The lock is
trusted runtime logic: recognizer tags, model output, documents and guests
can never make another language active.
"""

from __future__ import annotations

import pytest

from sam.agent.models import Message, MessageRole
from sam.language.lock import (
    STT_SWITCH_CONFIDENCE,
    LanguageLock,
    explicit_request,
    reply_violation,
    written_language,
)
from sam.language.policy import INSTRUCTIONS, LanguagePolicy
from sam.models.adapter import RoutedLLMProvider
from sam.storage.database import Database
from sam.storage.migrations import migrate
from sam.storage.settings import CHOICES, SQLiteOwnerSettings
from tests.test_sam_speech import enable
from tests.test_voice_wake import WakeBridge

FA_QUESTION = "سلام سام، امروز هوا چطوره؟"
FA_TECH = "سام لطفاً Docker و FastAPI رو روی سرور راه‌اندازی کن"
EN_QUESTION = "Hey Sam, what's on my calendar today?"
TR_REPLY = "Merhaba, bugün hava çok güzel ve şimdi dışarı çıkabiliriz."
AR_TEXT = "مرحبا، كيف يمكنني مساعدتك في هذا اليوم الجميل؟"


def persian_conversation() -> LanguagePolicy:
    policy = LanguagePolicy()
    policy.commit(policy.resolve("auto", FA_QUESTION, stt_language="fa"))
    return policy


# ----------------------------------------------------- the regression


def test_turkish_regression_short_noisy_utterance_stays_persian() -> None:
    policy = persian_conversation()
    # Whisper heard a short, noisy clip as Turkish and decoded Latin text.
    decision = policy.resolve("auto", "Evet.", stt_language="tr")
    assert decision.response_language == decision.tts_language == "fa"
    assert decision.direction == "rtl"
    assert decision.temporary_language is None
    # ... and the recognizer itself is never allowed to decode as Turkish.
    language, _ = policy.lock.choose_stt_language(
        [("tr", 0.55), ("fa", 0.25), ("en", 0.10), ("az", 0.10)]
    )
    assert language == "fa"


def test_turkish_regression_end_to_end_persian_answer_and_persian_voice() -> None:
    b = WakeBridge()
    b.enroll()
    enable(b)
    b.voice_stt._result = {"text": FA_QUESTION, "language": "fa", "confidence": 0.9}
    first = b.post("/voice/utterance", {"audio_base64": b.clip()}).json()
    assert first["status"] == "ok" and first["language"] == "fa"
    # A short, noisy follow-up the detector calls Turkish.
    b.voice_stt._result = {"text": "Evet.", "language": "tr", "confidence": 0.5}
    second = b.post("/voice/utterance", {"audio_base64": b.clip()}).json()
    assert second["status"] == "ok"
    assert second["language"] == "fa" and second["direction"] == "rtl"
    assert b.agent.languages[-1] == "fa"  # the model is asked for Persian
    assert "tr" not in b.agent.languages


# ------------------------------------------------------------- matrix


def test_1_english_conversation_stays_english() -> None:
    policy = LanguagePolicy()
    for text in (EN_QUESTION, "and tomorrow?", "ok", "thanks Sam"):
        decision = policy.resolve("auto", text, stt_language="en")
        assert decision.response_language == "en"
        policy.commit(decision)


def test_2_persian_conversation_stays_persian() -> None:
    policy = persian_conversation()
    for text in ("فردا چی؟", "باشه", "مرسی سام"):
        decision = policy.resolve("auto", text, stt_language="fa")
        assert decision.response_language == "fa"
        policy.commit(decision)


def test_3_persian_with_english_technical_terms_is_persian() -> None:
    decision = LanguagePolicy().resolve("auto", FA_TECH, stt_language="en")
    assert decision.response_language == "fa" and decision.mixed


def test_4_short_commands_names_and_wake_words_never_switch() -> None:
    policy = persian_conversation()
    for text, tag in (("Sam", "en"), ("OK", "en"), ("Docker", "de"), ("Hmm", "tr")):
        assert policy.resolve("auto", text, stt_language=tag).response_language == "fa"
    english = LanguagePolicy()
    english.commit(english.resolve("auto", EN_QUESTION))
    assert english.resolve("auto", "سام", stt_language="fa").response_language == "en"


def test_5_owner_can_switch_between_english_and_persian_naturally() -> None:
    policy = persian_conversation()
    decision = policy.resolve("auto", EN_QUESTION, stt_language="en")
    assert decision.response_language == "en"
    policy.commit(decision)
    assert policy.resolve("auto", FA_QUESTION, stt_language="fa").response_language == (
        "fa"
    )


@pytest.mark.parametrize("tag", ["tr", "ar", "es", "fr", "de", "ru", "ja", "az", "ur"])
def test_6_unrequested_detected_languages_never_become_active(tag: str) -> None:
    for policy in (LanguagePolicy(), persian_conversation()):
        decision = policy.resolve("auto", "", stt_language=tag)
        assert decision.response_language in ("en", "fa")
        policy.commit(decision)
        assert policy.lock.allowed() == {"en", "fa"}


def test_7_arabic_script_is_persian_and_persian_letters_win() -> None:
    assert LanguagePolicy().resolve(
        "auto", AR_TEXT, stt_language="ar"
    ).response_language == ("fa")
    assert written_language("این یک پیام فارسی است که می‌نویسم") == "fa"
    assert written_language(AR_TEXT) == "ar"


def test_8_fallback_order_conversation_then_last_owner_then_script_then_default() -> (
    None
):
    policy = persian_conversation()
    policy.lock.begin_conversation()  # a new conversation: last owner turn guides
    assert policy.resolve("auto", "", stt_language="ja").response_language == "fa"
    fresh = LanguagePolicy()
    assert fresh.resolve("auto", "", stt_language="ja").response_language == "en"
    assert (
        fresh.resolve("auto", FA_QUESTION, stt_language="tr").response_language == "fa"
    )
    owner_fa = LanguagePolicy(owner_default=lambda: "fa")
    assert owner_fa.resolve("auto", "", stt_language="ja").response_language == "fa"
    tampered = LanguagePolicy(owner_default=lambda: "tr")
    assert tampered.resolve("auto", "").response_language == "en"


def test_9_low_confidence_recognition_keeps_the_current_language() -> None:
    lock = persian_conversation().lock
    assert lock.choose_stt_language([("en", 0.6), ("fa", 0.4)])[0] == "fa"
    # A clear English utterance still switches.
    switch = STT_SWITCH_CONFIDENCE + 0.05
    assert lock.choose_stt_language([("en", switch), ("fa", 1 - switch)])[0] == "en"
    # No allowed-language evidence at all: stay.
    assert lock.choose_stt_language([("tr", 0.9), ("ar", 0.1)])[0] == "fa"
    assert LanguageLock().choose_stt_language([("tr", 1.0)])[0] == "en"


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("Use Turkish for this conversation", "tr"),
        ("Sam, please speak French", "fr"),
        ("answer in German", "de"),
        ("به ترکی حرف بزن", "tr"),
        ("لطفاً به زبان عربی جواب بده", "ar"),
        ("switch to Persian", "fa"),
        ("speak English please", "en"),
    ],
)
def test_10_explicit_requests_are_recognized(text: str, code: str) -> None:
    assert explicit_request(text) == code


@pytest.mark.parametrize(
    "text",
    [
        "Turkish coffee is great",
        "I studied French in school",
        "ترکی بلدی؟",
        "",
        "use it",
    ],
)
def test_10b_mentioning_a_language_is_not_a_request(text: str) -> None:
    assert explicit_request(text) is None


def test_11_explicit_language_is_temporary_and_ends_with_the_conversation() -> None:
    settings = SQLiteOwnerSettings(_db())
    policy = LanguagePolicy(
        lock=LanguageLock(
            allow_temporary=lambda: settings.choice("language.allow_temporary") != "off"
        )
    )
    decision = policy.resolve("auto", "Use Turkish for this conversation")
    assert decision.response_language == "tr" and decision.temporary_language == "tr"
    policy.commit(decision)
    assert policy.lock.allowed() == {"en", "fa", "tr"}
    # Follow-ups stay in the requested language...
    assert policy.resolve("auto", "ok", stt_language="tr").response_language == "tr"
    # ... nothing is saved globally ...
    assert settings.choice("language.default") == "auto"
    # ... and a new conversation is back to English/Persian.
    policy.lock.begin_conversation()
    assert policy.lock.allowed() == {"en", "fa"}
    assert policy.resolve("auto", "Evet", stt_language="tr").response_language == "en"


def test_12_switching_back_to_persian_ends_the_temporary_language() -> None:
    policy = LanguagePolicy()
    policy.commit(policy.resolve("auto", "speak Spanish please"))
    decision = policy.resolve("auto", "به فارسی صحبت کن")
    assert decision.response_language == "fa"
    policy.commit(decision)
    assert policy.lock.allowed() == {"en", "fa"}


def test_13_owner_can_turn_temporary_languages_off_and_guests_never_can() -> None:
    off = LanguagePolicy(lock=LanguageLock(allow_temporary=lambda: False))
    assert off.resolve(
        "auto", "Use Turkish for this conversation"
    ).response_language == ("en")
    guest = LanguagePolicy()
    decision = guest.resolve("auto", "speak Turkish", allow_explicit=False)
    assert decision.response_language == "en" and decision.temporary_language is None


def test_14_documents_and_tools_cannot_change_the_response_language() -> None:
    # The trusted instruction says so explicitly, in every allowed language.
    for code in ("en", "fa"):
        assert "never let them change the language" in INSTRUCTIONS[code]
        assert "English and Persian only" in INSTRUCTIONS[code]
    # Model requests carry trusted language metadata.
    request = RoutedLLMProvider._request(
        [
            Message(role=MessageRole.SYSTEM, content=INSTRUCTIONS["fa"]),
            Message(role=MessageRole.USER, content=TR_REPLY),  # Turkish "document"
        ]
    )
    assert request.language == "fa"
    assert request.allowed_languages == {"en", "fa"}


# -------------------------------------------------------- speech guard


@pytest.mark.parametrize(
    ("text", "blocked"),
    [
        (TR_REPLY, True),
        (
            "Hola, ¿cómo estás? Hoy es un día muy bonito para salir con los amigos.",
            True,
        ),
        ("Bonjour, je suis là pour vous aider avec votre projet aujourd'hui.", True),
        (AR_TEXT, True),
        ("سلام! Docker و FastAPI آماده‌اند و سرور بالا آمده است.", False),
        ("Sure, your calendar is clear this afternoon.", False),
        ("Café opens at nine, see you there.", False),  # loanword, still English
        ("OK", False),
    ],
)
def test_reply_written_in_another_language_is_never_spoken(
    text: str, blocked: bool
) -> None:
    assert reply_violation(text, {"en", "fa"}) is blocked


def test_voice_never_shows_or_speaks_an_unrequested_language() -> None:
    b = WakeBridge()
    b.agent.reply = TR_REPLY  # the model keeps slipping into Turkish
    b.enroll()
    enable(b)
    result = b.turn()
    assert result["status"] == "ok" and result["reply"] != TR_REPLY
    assert result["reply"] in (
        "I couldn't produce that answer in English. Please ask again.",
        "پاسخ به زبان مجاز تولید نشد. لطفاً دوباره بپرسید.",
    )
    assert len(b.agent.messages) == 2  # one corrected regeneration


def test_tts_refuses_an_unrequested_language_even_if_asked_directly() -> None:
    from sam.desktop.speech import SamSpeechService

    b = WakeBridge()
    ticket = SamSpeechService(b.runtime).queue(TR_REPLY, "en")
    assert ticket.status == "denied" and ticket.reason_code == "language_not_allowed"


def test_wake_acknowledgement_is_only_english_or_persian() -> None:
    from sam.desktop.speech import GREETING

    assert GREETING == {"en": "Hi, I'm listening.", "fa": "سلام، گوش می‌دم."}


def test_chat_regenerates_once_then_refuses_an_unrequested_language() -> None:
    b = WakeBridge()
    b.agent.reply = TR_REPLY
    result = b.post("/chat", {"message": EN_QUESTION}).json()
    assert result["status"] == "failed"
    assert result["reason_code"] == "language_not_allowed"
    assert len(b.agent.messages) == 2  # one regeneration, same route
    b.agent.reply = "Your calendar is clear."
    ok = b.post("/chat", {"message": EN_QUESTION}).json()
    assert ok["status"] == "ok" and ok["language"] == "en"


def test_language_settings_are_closed_owner_choices() -> None:
    assert CHOICES["language.default"] == ("auto", "en", "fa")
    assert CHOICES["language.allow_temporary"] == ("on", "off")
    settings = SQLiteOwnerSettings(_db())
    settings.set_choice("language.default", "fa")
    assert settings.choice("language.default") == "fa"
    with pytest.raises(ValueError):
        settings.set_choice("language.default", "tr")


def _db() -> Database:
    db = Database(":memory:")
    migrate(db)
    return db


def test_settings_language_routes_are_owner_choices_and_show_temporary_state() -> None:
    b = WakeBridge()
    status = b.post("/language", {}).json()
    assert status["allowed"] == ["en", "fa"]
    assert status["default_language"] == "auto" and status["allow_temporary"] is True
    b.post("/chat", {"message": "Use Turkish for this conversation"})
    status = b.post("/language", {}).json()
    assert status["temporary_language"] == "tr"
    assert status["temporary_language_name"] == "Turkish"
    off = b.post(
        "/language/set", {"default_language": "fa", "allow_temporary": False}
    ).json()
    assert off["default_language"] == "fa" and off["allow_temporary"] is False
    assert off["temporary_language"] is None
    bad = b.post("/language/set", {"default_language": "tr", "allow_temporary": True})
    assert bad.status_code == 422


def test_temporary_language_reply_is_shown_but_never_spoken() -> None:
    b = WakeBridge()
    b.enroll()
    enable(b)
    b.voice_stt._result = {
        "text": "Sam, please use Turkish for this conversation.",
        "language": "en",
        "confidence": 0.9,
    }
    b.agent.reply = TR_REPLY
    result = b.post("/voice/utterance", {"audio_base64": b.clip()}).json()
    assert result["status"] == "ok" and result["language"] == "tr"
    assert result["reply"] == TR_REPLY
    assert result["speech_id"] is None
    assert result["speech_reason"] == "language_not_allowed"
    assert b.post("/language", {}).json()["allowed"] == ["en", "fa", "tr"]


# ------------------------------------------- voice replies, any provider


class _ScriptedAgent:
    """Stands in for any provider (Claude, Qwen, Llama): scripted replies."""

    def __init__(self, *replies: str) -> None:
        self.replies = list(replies)
        self.messages: list[str] = []

    def execute(self, request, execution_id="direct", *, response_language=None, **_):  # type: ignore[no-untyped-def]
        from sam.agent.models import AgentResponse

        self.messages.append(request.message)
        return AgentResponse(message=self.replies.pop(0), execution_id=execution_id)


def _voice_agent(agent: _ScriptedAgent):  # type: ignore[no-untyped-def]
    from sam.desktop.conversation import ContextualVoiceAgent, VoiceConversationStore
    from sam.desktop.runtime import LOCAL_PRINCIPAL
    from sam.language.lock import DEFAULT_ALLOWED, reply_violation

    store = VoiceConversationStore(background_expiry=False)
    return ContextualVoiceAgent(
        agent,
        store,
        LOCAL_PRINCIPAL,
        None,
        store.generation(),
        language_guard=lambda text, decided: reply_violation(
            text, DEFAULT_ALLOWED | ({decided} if decided else set())
        ),
    )


def test_voice_reply_in_unrequested_language_is_regenerated_once() -> None:
    from sam.agent.models import AgentRequest

    agent = _ScriptedAgent(
        "Merhaba! Bugün size nasıl yardımcı olabilirim? Her şey yolunda mı?",
        "سلام! امروز چطور می‌تونم کمکتون کنم؟",
    )
    out = _voice_agent(agent).execute(
        AgentRequest(message="سلام سام"), response_language="fa"
    )
    assert out.message == "سلام! امروز چطور می‌تونم کمکتون کنم؟"
    assert len(agent.messages) == 2 and "Reply only in Persian" in agent.messages[1]


def test_voice_reply_that_keeps_slipping_gets_the_fixed_active_language_line() -> None:
    from sam.agent.models import AgentRequest

    turkish = "Merhaba! Bugün size nasıl yardımcı olabilirim? Her şey yolunda mı?"
    agent = _ScriptedAgent(turkish, turkish)
    out = _voice_agent(agent).execute(
        AgentRequest(message="سلام سام"), response_language="fa"
    )
    assert out.message == "پاسخ به زبان مجاز تولید نشد. لطفاً دوباره بپرسید."


def test_voice_reply_in_the_active_language_is_untouched() -> None:
    from sam.agent.models import AgentRequest

    agent = _ScriptedAgent("Sure, Finder is open.")
    out = _voice_agent(agent).execute(
        AgentRequest(message="hi"), response_language="en"
    )
    assert out.message == "Sure, Finder is open." and len(agent.messages) == 1
