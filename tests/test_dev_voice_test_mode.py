"""Development Voice Test Mode: the owner speaker check is bypassed (visibly)
for ordinary voice turns and the wake phrase, and NOTHING else changes.

Fake local recognizer, fake speaker embedder and a stub agent: no model,
provider, microphone or Keychain is ever used."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from sam.core.config import Settings
from sam.desktop.voice_mode import (
    BYPASS_NOTICE,
    DevelopmentVoiceSettings,
    owner_settings_for,
)
from sam.storage.settings import InMemoryOwnerSettings
from sam.voice.agent_boundary import VoiceAgentBoundary
from tests.career_support import OFFICIAL_URL
from tests.test_career_desktop import import_body
from tests.test_voice_wake import WakeBridge
from tests.voice_identity_support import OTHER_VOICE, OWNER_VOICE

BYPASS = "development_bypass"


def dev(**kw: Any) -> WakeBridge:
    return WakeBridge(voice_identity_mode=BYPASS, **kw)


# ------------------------------------------------------------ trusted source


def test_the_default_mode_is_owner_verified() -> None:
    assert Settings().voice_identity_mode == "owner_verified"
    b = WakeBridge()
    assert b.get("/status").json()["voice_identity_mode"] == "owner_verified"


def test_only_the_two_known_modes_are_accepted() -> None:
    with pytest.raises(ValidationError):
        Settings(voice_identity_mode="off")  # type: ignore[arg-type]


def test_no_route_can_switch_the_mode() -> None:
    b = WakeBridge()
    # Extra fields are refused by the strict request models, and nothing the
    # owner, a guest, a model or remote content sends reaches the setting.
    r = b.post("/voice/activation", {"enabled": True, "voice_identity_mode": BYPASS})
    assert r.status_code == 422
    assert b.get("/status").json()["voice_identity_mode"] == "owner_verified"
    assert b.runtime.voice_identity_mode == "owner_verified"


def test_the_mode_is_reported_in_status() -> None:
    status = dev().get("/status").json()
    assert status["voice_identity_mode"] == BYPASS
    assert BYPASS_NOTICE == "Development voice identity bypass enabled"


# ------------------------------------------------------- what it does allow


def test_voice_activation_and_spoken_replies_default_on_without_enrollment() -> None:
    b = dev()
    assert b.get("/status").json()["voice_activation"] == "on"
    assert b.runtime.owner_settings.voice_responses() is True


def test_saying_sam_wakes_without_enrollment_or_a_speaker_check() -> None:
    b = dev()
    woke = b.wake_clip()
    assert woke["status"] == "ok" and woke["wake"] is True
    assert woke["owner_verified"] is False
    assert woke["identity_mode"] == BYPASS
    assert b.embedder.call_count == 0  # the short wake clip is never embedded
    assert b.agent.messages == []  # the greeting needs no model call


def test_an_ordinary_turn_reaches_the_agent_without_enrollment() -> None:
    b = dev(text="what phase are we working on")
    reply = b.turn()
    assert reply["status"] == "ok", reply
    assert reply["speaker"] == "owner"
    assert reply["speaker_result"] == BYPASS
    assert b.agent.messages == ["what phase are we working on"]
    assert b.embedder.call_count == 0


def test_a_stop_phrase_still_ends_the_conversation_without_a_model_call() -> None:
    b = dev(text="Sam, go to sleep.")
    ended = b.turn()
    assert ended["reason_code"] == "conversation_ended"
    assert b.agent.messages == []


# ---------------------------------------------------- what it never changes


def test_an_unverified_voice_can_never_satisfy_a_confirmation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[str | None] = []
    original = VoiceAgentBoundary.handle_voice

    def spy(self: VoiceAgentBoundary, request: Any, **kw: Any) -> Any:
        seen.append(kw.get("confirmation_id"))
        return original(self, request, **kw)

    monkeypatch.setattr(VoiceAgentBoundary, "handle_voice", spy)
    b = dev()
    b.post(
        "/voice/utterance",
        {"audio_base64": b.clip(OWNER_VOICE), "confirmation_id": "c" * 32},
    )
    assert seen == [None]


def test_owner_permissions_are_unchanged_and_career_cannot_submit_or_send() -> None:
    normal = WakeBridge().get("/permissions").json()["grants"]
    bypassed = dev().get("/permissions").json()["grants"]
    key = lambda g: (g["resource"], g["action"], g.get("scope"))  # noqa: E731
    assert sorted(map(key, normal)) == sorted(map(key, bypassed))
    career = {g["action"] for g in bypassed if g["resource"] == "career"}
    assert "submit" not in career and "send" not in career
    b = dev()
    item = b.post("/career/opportunity", import_body(url=OFFICIAL_URL)).json()
    draft = b.post(
        "/career/draft", {"action": "create", "opportunity_id": item["item_id"]}
    ).json()
    submitted = b.post("/career/submit", {"draft_id": draft["item_id"]}).json()
    assert submitted["status"] != "ok"


def test_guest_mode_still_runs_the_real_speaker_check() -> None:
    b = dev()
    b.enroll()
    started = b.start_guest()
    assert started["status"] == "ok", started
    reply = b.turn(OTHER_VOICE)
    # A guest stays a guest: test mode never turns another voice into the owner.
    assert reply["speaker"] == "guest"
    assert reply.get("speaker_result") != BYPASS
    assert b.embedder.call_count > 0


def test_external_speech_consent_is_never_defaulted_on() -> None:
    b = dev()
    assert b.runtime.owner_settings.voice_external() is False


def test_test_mode_defaults_are_session_only_and_never_persisted() -> None:
    inner = InMemoryOwnerSettings()
    wrapped = owner_settings_for(BYPASS, inner)
    assert isinstance(wrapped, DevelopmentVoiceSettings)
    assert wrapped.voice_activation() and wrapped.voice_responses()
    wrapped.set_voice_activation(False)
    wrapped.set_voice_responses(False)
    assert inner.voice_activation() is False and inner.voice_responses() is False
    wrapped.set_voice_activation(True)
    assert inner.voice_activation() is False  # still not written through
    assert owner_settings_for("owner_verified", inner) is inner
