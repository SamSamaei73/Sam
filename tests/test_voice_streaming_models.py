"""Streaming speech, voice speaking style, voice + Knowledge, AI model modes."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from sam.desktop.models import SpeechProfile  # noqa: F401  (import smoke)
from sam.models.errors import ProviderFailure
from sam.models.providers import claude_subscription as cs
from sam.voice.speaking_style import PhraseBuffer, spoken_text
from tests.knowledge_support import ZORBLAX_PAGES, ContextAgent, make_pdf
from tests.test_knowledge_library import import_doc
from tests.test_voice_wake import WakeBridge

STREAM = "ab" * 16


# ----------------------------------------------------------- speaking style


def test_spoken_text_never_reads_markdown_urls_or_citation_tags() -> None:
    reply = (
        "## Answer\n**Seven** handshakes are needed [S1].\n"
        "- See https://example.com/x for more\n- `relay` opens after"
    )
    spoken = spoken_text(reply)
    assert "#" not in spoken and "*" not in spoken and "`" not in spoken
    assert "http" not in spoken and "[S1]" not in spoken
    assert "Seven handshakes are needed." in spoken


def test_phrase_buffer_releases_whole_sentences_in_order() -> None:
    buffer = PhraseBuffer()
    out: list[str] = []
    for piece in [
        "Retrieval augmented gen",
        "eration finds passages. Then the language",
        " model answers. Done",
    ]:
        out += buffer.feed(piece)
    assert out == [
        "Retrieval augmented generation finds passages.",
        "Then the language model answers.",
    ]
    assert buffer.flush() == "Done"


def test_phrase_buffer_holds_code_blocks_back() -> None:
    buffer = PhraseBuffer()
    assert buffer.feed("Here is code: ```x = 1. y = 2. z = 3.") == []


# ------------------------------------------------- Claude streaming boundary


def _event(**kw: Any) -> bytes:
    return (json.dumps(kw) + "\n").encode()


INIT = dict(
    type="system",
    subtype="init",
    apiKeySource="none",
    tools=[],
    mcp_servers=[],
    model="claude-opus-5-5",
)


def _delta(index: int, kind: str, **payload: Any) -> bytes:
    return _event(
        type="stream_event",
        event={
            "type": "content_block_delta",
            "index": index,
            "delta": {"type": kind, **payload},
        },
    )


def _start(index: int, kind: str) -> bytes:
    return _event(
        type="stream_event",
        event={
            "type": "content_block_start",
            "index": index,
            "content_block": {"type": kind},
        },
    )


def test_only_attested_answer_text_is_forwarded_never_thinking() -> None:
    got: list[str] = []
    forwarder = cs.DeltaForwarder(got.append, frozenset({"opus"}))
    # Nothing before the init attestation.
    forwarder.feed(_start(0, "text") + _delta(0, "text_delta", text="early"))
    forwarder.feed(_event(**INIT))
    forwarder.feed(
        _start(0, "thinking") + _delta(0, "thinking_delta", thinking="secret plan")
    )
    forwarder.feed(_start(1, "text") + _delta(1, "text_delta", text="Hel"))
    forwarder.feed(_delta(1, "text_delta", text="lo")[:10])
    forwarder.feed(_delta(1, "text_delta", text="lo")[10:])
    assert got == ["Hel", "lo"]


@pytest.mark.parametrize(
    "init",
    [
        {**INIT, "model": "claude-fable-5-2"},  # not the owner's mode
        {**INIT, "apiKeySource": "user"},  # API key, not the subscription
        {**INIT, "tools": ["Bash"]},
    ],
)
def test_streaming_is_refused_for_unattested_runs(init: dict[str, Any]) -> None:
    got: list[str] = []
    forwarder = cs.DeltaForwarder(got.append, frozenset({"opus", "sonnet"}))
    forwarder.feed(
        _event(**init) + _start(0, "text") + _delta(0, "text_delta", text="x")
    )
    assert got == []


def test_final_output_from_an_unselected_model_is_refused() -> None:
    lines = _event(**{**INIT, "model": "claude-fable-5-2"}) + _event(
        type="result", subtype="success", is_error=False, result="hi"
    )
    with pytest.raises(ProviderFailure) as caught:
        cs.parse_output(lines, 0, families=frozenset({"opus", "sonnet"}))
    assert caught.value.code == "model_not_selected"


@pytest.mark.parametrize(
    ("mode", "model", "effort"),
    [
        ("fast", "haiku", "low"),
        ("balanced", "opus", "medium"),
        ("deep", "opus", "high"),
    ],
)
def test_modes_map_only_to_subscription_models(
    mode: str, model: str, effort: str
) -> None:
    argv = cs.build_argv(Path("/x/claude"), mode=mode)
    assert argv[argv.index("--model") + 1] == model
    assert argv[argv.index("--effort") + 1] == effort
    assert "fable" not in argv  # may bill usage credits: never selected
    cs.verify_isolation(argv)  # every isolation flag is still present


# ------------------------------------------------------- AI model mode route


def test_owner_can_switch_reasoning_mode_only_to_known_modes() -> None:
    b = WakeBridge()
    assert b.post("/models/mode", {"mode": "deep"}).status_code == 200
    assert b.runtime.owner_settings.choice("model.reasoning_mode") == "deep"
    assert b.post("/models/mode", {"mode": "fable"}).status_code == 422
    assert b.post("/models/mode", {"mode": "fast", "model": "x"}).status_code == 422


# ---------------------------------------------- voice + Knowledge + streaming


def _speech_spy(bridge: WakeBridge) -> list[str]:
    spoken: list[str] = []

    def queue(text: str, language: str, **_: Any) -> Any:
        spoken.append(text)
        return SimpleNamespace(
            status="ok", speech_id=f"{len(spoken):032x}", reason_code=None
        )

    bridge.runtime.sam_speech.queue = queue  # type: ignore[method-assign]
    return spoken


def test_voice_question_about_a_document_is_grounded_and_spoken_naturally() -> None:
    agent = ContextAgent(
        reply="According to the paper you added, it takes seven handshakes. [S1]"
    )
    b = WakeBridge(
        voice_identity_mode="development_bypass",
        agent=agent,
        text="What does the document I added say about the Zorblax protocol?",
    )
    import_doc(b, make_pdf(ZORBLAX_PAGES))
    spoken = _speech_spy(b)
    body = b.post(
        "/voice/utterance",
        {"audio_base64": b.clip(), "hands_free": True, "stream_id": STREAM},
    ).json()
    assert body["status"] == "ok", body
    # Grounded: the passage (page 3) reached the model as trusted context, with
    # the speaking-style policy; the citation is returned for History.
    context = agent.contexts[-1]
    assert any("seven handshakes" in part.lower() for part in context)
    assert any("speaking out loud" in part for part in context)
    assert [(c["document"], c["page"]) for c in body["citations"]] == [
        ("Quillfeather Report.pdf", 3)
    ]
    # Spoken naturally: no citation syntax read aloud; phrases were streamed.
    assert body["speech_stream"] == STREAM and body["speech_id"] is None
    assert spoken and all("[S" not in s for s in spoken)
    assert "According to the paper you added" in " ".join(spoken)
    polled = b.post("/voice/stream", {"stream_id": STREAM, "after": 0}).json()
    assert polled["done"] is True and len(polled["speech_ids"]) == len(spoken)
    assert body["reply"].endswith("seven handshakes.")


def test_stream_ids_are_single_use_and_unknown_streams_are_rejected() -> None:
    b = WakeBridge(voice_identity_mode="development_bypass", text="hello")
    _speech_spy(b)
    first = b.post(
        "/voice/utterance",
        {"audio_base64": b.clip(), "hands_free": True, "stream_id": STREAM},
    ).json()
    assert first["speech_stream"] == STREAM
    again = b.post(
        "/voice/utterance",
        {"audio_base64": b.clip(), "hands_free": True, "stream_id": STREAM},
    ).json()
    assert again["speech_stream"] is None and again["speech_id"]  # not reused
    unknown = b.post("/voice/stream", {"stream_id": "cd" * 16}).json()
    assert unknown["status"] == "rejected" and unknown["speech_ids"] == []
