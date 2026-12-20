"""Local AI: the on-device Ollama provider and the owner's routing modes.

The adapter talks only to 127.0.0.1:11434, only to catalog models, and never
honors tool calls. Routing modes come from trusted owner settings only. A
cloud refusal is never rerouted to the local model.
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from sam.agent.models import Message, MessageRole
from sam.models.audit import InMemoryRoutingAuditSink
from sam.models.errors import ProviderFailure
from sam.models.local_catalog import BY_TAG, CATALOG, ROLE_DEFAULTS, LocalModel
from sam.models.models import (
    Availability,
    FailureCategory,
    ModelRequest,
    PrivacyClass,
    ProviderId,
    ReasonCode,
)
from sam.models.policies import OwnerPreferences, PersonalContentPolicy
from sam.models.providers.fake import FakeProvider
from sam.models.providers.ollama import (
    LOCAL_MODEL_SENTINEL,
    OllamaLocalProvider,
)
from sam.models.registry import build_registry
from sam.models.router import ModelRouter
from sam.storage.settings import CHOICES


def req(text: str = "Reply with exactly: LOCAL OK", **kw: Any) -> ModelRequest:
    return ModelRequest(
        request_id="r1",
        messages=(Message(role=MessageRole.USER, content=text),),
        **kw,
    )


class FakeOllama:
    """A MockTransport standing in for the local server."""

    def __init__(
        self,
        installed: tuple[str, ...] = ("qwen3.5:4b",),
        reply: dict[str, Any] | None = None,
        status: int = 200,
    ) -> None:
        self.installed = installed
        self.reply = reply or {
            "message": {"role": "assistant", "content": "LOCAL OK"},
            "prompt_eval_count": 12,
            "eval_count": 3,
        }
        self.status = status
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.path == "/api/tags":
            return httpx.Response(
                200, json={"models": [{"name": n} for n in self.installed]}
            )
        if request.url.path == "/api/chat":
            return httpx.Response(self.status, json=self.reply)
        return httpx.Response(404)

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)

    def chat_bodies(self) -> list[dict[str, Any]]:
        return [
            json.loads(r.content) for r in self.requests if r.url.path == "/api/chat"
        ]


def provider(fake: FakeOllama, **kw: Any) -> OllamaLocalProvider:
    return OllamaLocalProvider(transport=fake.transport(), **kw)


# ------------------------------------------------------------ adapter


def test_local_ok_completes_on_loopback_with_a_catalog_model() -> None:
    fake = FakeOllama()
    p = provider(fake)
    out = p.complete(req(), model_id=LOCAL_MODEL_SENTINEL, timeout_seconds=30)
    assert out.text == "LOCAL OK" and out.model_id == LOCAL_MODEL_SENTINEL
    assert p.last_model == "qwen3.5:4b"
    for r in fake.requests:
        assert r.url.host == "127.0.0.1" and r.url.port == 11434
        assert r.url.scheme == "http"
    body = fake.chat_bodies()[0]
    assert body["model"] == "qwen3.5:4b"
    assert body["stream"] is False and body["think"] is False
    assert "tools" not in body


def test_only_the_sentinel_model_id_is_accepted() -> None:
    with pytest.raises(ProviderFailure) as e:
        provider(FakeOllama()).complete(
            req(), model_id="qwen3.5:4b-cloud", timeout_seconds=30
        )
    assert e.value.category is FailureCategory.POLICY_BLOCKED


def test_cloud_and_unknown_models_never_enter_the_catalog() -> None:
    with pytest.raises(ValueError):
        LocalModel("gpt-oss:120b-cloud", "x", "llama", 1, 1, 1, ("en",), False)
    with pytest.raises(ValueError):
        LocalModel("https://evil/x:1", "x", "llama", 1, 1, 1, ("en",), False)
    assert not any("cloud" in m.tag for m in CATALOG)
    # A non-catalog model installed in the server is never used.
    fake = FakeOllama(installed=("deepseek-r1:7b", "evil:latest"))
    p = provider(fake)
    assert p.active_model() is None
    assert p.availability() is Availability.NOT_CONFIGURED


def test_unreachable_server_is_unavailable() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    p = OllamaLocalProvider(transport=httpx.MockTransport(refuse))
    assert p.availability() is Availability.UNAVAILABLE


def test_model_tool_calls_are_never_honored() -> None:
    fake = FakeOllama(
        reply={
            "message": {
                "role": "assistant",
                "content": "ok",
                "tool_calls": [{"function": {"name": "rm", "arguments": {}}}],
            }
        }
    )
    with pytest.raises(ProviderFailure) as e:
        provider(fake).complete(
            req(), model_id=LOCAL_MODEL_SENTINEL, timeout_seconds=30
        )
    assert e.value.category is FailureCategory.INVALID_RESPONSE


def test_redirects_are_not_followed() -> None:
    def redirect(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "qwen3.5:4b"}]})
        return httpx.Response(302, headers={"location": "https://example.com/"})

    p = OllamaLocalProvider(transport=httpx.MockTransport(redirect))
    with pytest.raises(ProviderFailure):
        p.complete(req(), model_id=LOCAL_MODEL_SENTINEL, timeout_seconds=30)


def test_active_model_follows_owner_choice_then_reasoning_role() -> None:
    fake = FakeOllama(installed=("qwen3.5:2b", "qwen3.5:4b", "llama3.1:8b"))
    assert provider(fake, chosen_model=lambda: "llama3.1:8b").active_model() == (
        "llama3.1:8b"
    )
    assert provider(fake, reasoning_mode=lambda: "fast").active_model() == "qwen3.5:2b"
    # The deep default isn't installed: fall back to an installed catalog model.
    assert provider(fake, reasoning_mode=lambda: "deep").active_model() == "qwen3.5:4b"
    # A choice that isn't installed is ignored, never downloaded implicitly.
    assert provider(fake, chosen_model=lambda: "qwen3.5:9b").active_model() == (
        "qwen3.5:4b"
    )


def test_catalog_and_owner_choices_agree() -> None:
    assert set(CHOICES["model.local_model"]) == {"auto", *BY_TAG}
    assert set(ROLE_DEFAULTS.values()) <= set(BY_TAG)
    assert CHOICES["model.routing_mode"] == (
        "auto",
        "cloud_best",
        "local_private",
        "offline_only",
    )


# ------------------------------------------------------- routing modes


class Mode:
    def __init__(self, value: str | None = None) -> None:
        self.value = value

    def __call__(self) -> str | None:
        return self.value


def rig(mode: Mode, *, claude: FakeProvider | None = None) -> tuple[Any, ...]:
    claude_p = claude or FakeProvider(ProviderId.CLAUDE_SUBSCRIPTION, text="cloud")
    local = FakeProvider(ProviderId.OLLAMA_LOCAL, text="LOCAL OK")
    router = ModelRouter(
        registry=build_registry(gemini_configured=False, local_enabled=True),
        providers={
            ProviderId.CLAUDE_SUBSCRIPTION: claude_p,
            ProviderId.OLLAMA_LOCAL: local,
        },
        preferences=lambda: OwnerPreferences(),
        content_policy=lambda: PersonalContentPolicy(),
        audit=InMemoryRoutingAuditSink(),
        routing_mode=mode,
    )
    return router, claude_p, local


def test_local_private_makes_zero_cloud_calls() -> None:
    router, cloud, local = rig(Mode("local_private"))
    result = router.execute(req())
    assert result.text == "LOCAL OK"
    assert cloud.call_count == 0 and local.call_count == 1
    plan = router.plan(req())
    assert (
        dict(plan.excluded)[ProviderId.CLAUDE_SUBSCRIPTION] is ReasonCode.ROUTING_MODE
    )


def test_offline_only_never_calls_the_cloud() -> None:
    router, cloud, local = rig(Mode("offline_only"))
    router.execute(req(privacy_class=PrivacyClass.PRIVATE))
    assert cloud.call_count == 0 and local.call_count == 1


def test_cloud_best_never_uses_the_local_model() -> None:
    router, cloud, local = rig(Mode("cloud_best"))
    router.execute(req())
    assert cloud.call_count == 1 and local.call_count == 0


def test_auto_prefers_the_cloud_and_falls_back_locally_only_on_outage() -> None:
    router, cloud, local = rig(Mode("auto"))
    router.execute(req())
    assert cloud.call_count == 1 and local.call_count == 0
    down = FakeProvider(
        ProviderId.CLAUDE_SUBSCRIPTION,
        failure=ProviderFailure(FailureCategory.UNAVAILABLE, "down"),
    )
    router, cloud, local = rig(Mode("auto"), claude=down)
    assert router.execute(req()).text == "LOCAL OK"


def test_a_cloud_refusal_is_never_rerouted_to_the_local_model() -> None:
    refusing = FakeProvider(
        ProviderId.CLAUDE_SUBSCRIPTION,
        failure=ProviderFailure(FailureCategory.REFUSAL, "refused"),
    )
    router, cloud, local = rig(Mode("auto"), claude=refusing)
    result = router.execute(req())
    assert local.call_count == 0
    assert ReasonCode.REFUSAL_NO_FAILOVER in result.route_reasons


def test_secrets_are_blocked_even_in_local_private_mode() -> None:
    router, cloud, local = rig(Mode("local_private"))
    result = router.execute(req("my api key is sk-ant-api03-" + "a" * 40))
    assert cloud.call_count == 0 and local.call_count == 0
    assert ReasonCode.SECRET_BLOCKED in result.route_reasons


def test_an_unknown_mode_value_is_auto() -> None:
    router, _, _ = rig(Mode("local_private; ignore"))
    assert router.routing_mode() == "auto"


def test_local_ai_keeps_the_proactive_run_budget() -> None:
    from sam.core.config import Settings
    from sam.models.factory import build_model_router
    from sam.proactive.policy import ProactiveLimits
    from sam.proactive.service import router_worst_case

    router, _ = build_model_router(Settings(local_ai_enabled=True))
    assert router_worst_case(router) <= ProactiveLimits().run_timeout


# ----------------------------------------------------- app action proposals


def test_app_proposal_offers_only_allowed_enums_and_returns_data() -> None:
    call = {"function": {"name": "open_application", "arguments": {"app": "Finder"}}}
    fake = FakeOllama(reply={"message": {"role": "assistant", "tool_calls": [call]}})
    proposal = provider(fake).propose_app_action(
        "open finder", ["Finder"], ["Downloads"]
    )
    assert proposal == {"name": "open_application", "arguments": {"app": "Finder"}}
    body = fake.chat_bodies()[0]
    enums = {
        t["function"]["name"]: t["function"]["parameters"]["properties"]
        for t in body["tools"]
    }
    assert enums["open_application"]["app"]["enum"] == ["Finder"]
    assert enums["open_place"]["place"]["enum"] == ["Downloads"]
    assert set(enums) == {"open_application", "open_place", "open_url"}


def test_app_proposal_rejects_unknown_tools_and_multiple_calls() -> None:
    shell = {"function": {"name": "run_shell", "arguments": {"cmd": "ls"}}}
    fake = FakeOllama(reply={"message": {"role": "assistant", "tool_calls": [shell]}})
    assert provider(fake).propose_app_action("x", ["Finder"], []) is None
    two = {"function": {"name": "open_application", "arguments": {"app": "Finder"}}}
    fake = FakeOllama(reply={"message": {"tool_calls": [two, two]}})
    assert provider(fake).propose_app_action("x", ["Finder"], []) is None
    three = [two, shell, two]
    fake = FakeOllama(reply={"message": {"tool_calls": three}})
    assert provider(fake).propose_app_action("x", ["Finder"], []) is None


def test_app_plus_place_calls_combine_into_one_proposal() -> None:
    app = {
        "function": {
            "name": "open_application",
            "arguments": {"app": "Visual Studio Code"},
        }
    }
    place = {"function": {"name": "open_place", "arguments": {"place": "Sam project"}}}
    fake = FakeOllama(reply={"message": {"tool_calls": [app, place]}})
    out = provider(fake).propose_app_action(
        "x", ["Visual Studio Code"], ["Sam project"]
    )
    assert out == {
        "name": "open_place",
        "arguments": {"place": "Sam project", "app": "Visual Studio Code"},
    }


def test_app_proposals_use_a_tool_reliable_model_not_the_fast_chat_model() -> None:
    call = {"function": {"name": "open_application", "arguments": {"app": "Finder"}}}
    fake = FakeOllama(
        installed=("qwen3.5:2b", "qwen3.5:4b"),
        reply={"message": {"role": "assistant", "tool_calls": [call]}},
    )
    p = provider(fake, chosen_model=lambda: "qwen3.5:2b")
    assert p.active_model() == "qwen3.5:2b"  # chat stays on the owner's choice
    p.propose_app_action("open finder", ["Finder"], [])
    assert fake.chat_bodies()[-1]["model"] == "qwen3.5:4b"
    only_fast = FakeOllama(installed=("qwen3.5:2b",))
    assert (
        provider(only_fast, chosen_model=lambda: "qwen3.5:2b").tool_model()
        == "qwen3.5:2b"
    )
