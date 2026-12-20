"""On-device text completions through a LOCAL Ollama server.

* **Loopback only:** the endpoint is the constant ``http://127.0.0.1:11434``.
  No host, URL or port can come from a request, a prompt or model output.
  Redirects and environment proxies are never followed.
* **Allowlisted models:** Sam's reviewed catalog only
  (``sam.models.local_catalog``). Cloud-hosted Ollama models are rejected, and
  Sam's managed server runs with ``OLLAMA_NO_CLOUD=1``.
* **Text only:** no tools reach the model through this adapter. A model's
  proposed action is plain text that Sam's trusted router and the
  PermissionEngine decide on. The model never executes anything.
* **Not a fallback for refusals:** the ModelRouter never fails over on a
  refusal. This adapter is reached only by the owner's routing mode or an
  availability failure.

Protocol reference (checked 2026-12-20): https://docs.ollama.com/api
"""

from __future__ import annotations

import json
import math
import threading
import time
from collections.abc import Callable
from typing import Any

import httpx

from sam.agent.models import MessageRole
from sam.models.errors import ProviderFailure
from sam.models.local_catalog import (
    BY_TAG,
    OLLAMA_BASE,
    ROLE_DEFAULTS,
    TOOL_RELIABLE,
    LocalRole,
)
from sam.models.models import (
    MAX_RESULT_CHARS,
    Availability,
    FailureCategory,
    ModelRequest,
    ProviderId,
    ProviderOutput,
    UsageMetadata,
)

LOCAL_MODEL_SENTINEL = "local_default"
MAX_REQUEST_BYTES = 1_000_000
MAX_RESPONSE_BYTES = 2_000_000
_PROBE_TTL = 5.0
_ROLES: dict[str, LocalRole] = {"fast": "fast", "balanced": "balanced", "deep": "deep"}


def _client(transport: httpx.BaseTransport | None, timeout: float) -> httpx.Client:
    return httpx.Client(
        base_url=OLLAMA_BASE,
        transport=transport,
        timeout=httpx.Timeout(timeout),
        trust_env=False,  # never an environment proxy
        follow_redirects=False,
        http2=False,
    )


class OllamaLocalProvider:
    provider_id = ProviderId.OLLAMA_LOCAL

    def __init__(
        self,
        *,
        transport: httpx.BaseTransport | None = None,
        reasoning_mode: Callable[[], str | None] | None = None,
        chosen_model: Callable[[], str | None] | None = None,
    ) -> None:
        self._transport = transport
        self._mode = reasoning_mode or (lambda: None)
        self._chosen = chosen_model or (lambda: None)
        self._lock = threading.Lock()
        self._probe_at = 0.0
        self._installed: frozenset[str] = frozenset()
        self._reachable = False
        self.last_model: str | None = None

    def __repr__(self) -> str:
        return "OllamaLocalProvider(loopback)"

    def set_sources(
        self,
        *,
        reasoning_mode: Callable[[], str | None] | None = None,
        chosen_model: Callable[[], str | None] | None = None,
    ) -> None:
        if reasoning_mode is not None:
            self._mode = reasoning_mode
        if chosen_model is not None:
            self._chosen = chosen_model

    # ------------------------------------------------------------ status

    def installed_models(self, *, refresh: bool = False) -> frozenset[str]:
        """Catalog models installed in the local server (cached briefly)."""

        with self._lock:
            if not refresh and time.monotonic() - self._probe_at < _PROBE_TTL:
                return self._installed
        installed: frozenset[str] = frozenset()
        reachable = False
        try:
            with _client(self._transport, 2.0) as client:
                response = client.get("/api/tags")
            if response.status_code == 200 and len(response.content) < 1_000_000:
                reachable = True
                data = response.json()
                names = {
                    m.get("name") for m in data.get("models", []) if isinstance(m, dict)
                }
                installed = frozenset(
                    n for n in names if isinstance(n, str) and n in BY_TAG
                )
        except Exception:
            reachable = False
        with self._lock:
            self._installed, self._reachable = installed, reachable
            self._probe_at = time.monotonic()
        return installed

    def reachable(self) -> bool:
        self.installed_models()
        return self._reachable

    def tool_model(self) -> str | None:
        """The model for app-action proposals: the owner's choice if it is
        tool-reliable, else the first installed tool-reliable model, else
        the active model (still validated + PermissionEngine-checked)."""

        installed = self.installed_models()
        try:
            chosen = self._chosen()
        except Exception:
            chosen = None
        if chosen in TOOL_RELIABLE and chosen in installed:
            return chosen
        for tag in TOOL_RELIABLE:
            if tag in installed:
                return tag
        return self.active_model()

    def active_model(self) -> str | None:
        """The model Sam uses now: the owner's choice, else the role default
        for the reasoning mode, else any installed catalog model."""

        installed = self.installed_models()
        try:
            chosen = self._chosen()
        except Exception:
            chosen = None
        if chosen in installed:
            return chosen
        try:
            mode = self._mode()
        except Exception:
            mode = None
        role = _ROLES.get(mode or "", "balanced")
        default = ROLE_DEFAULTS[role]
        if default in installed:
            return default
        for candidate in (ROLE_DEFAULTS["balanced"], ROLE_DEFAULTS["fast"], *BY_TAG):
            if candidate in installed:
                return candidate
        return None

    def availability(self) -> Availability:
        if not self.reachable():
            return Availability.UNAVAILABLE
        return (
            Availability.AVAILABLE
            if self.active_model() is not None
            else Availability.NOT_CONFIGURED
        )

    # -------------------------------------------------------- completion

    def complete(
        self, request: ModelRequest, *, model_id: str, timeout_seconds: float
    ) -> ProviderOutput:
        if model_id != LOCAL_MODEL_SENTINEL:
            raise ProviderFailure(FailureCategory.POLICY_BLOCKED, "model_not_allowed")
        if not math.isfinite(timeout_seconds) or not 0 < timeout_seconds <= 300:
            raise ProviderFailure(FailureCategory.POLICY_BLOCKED, "bad_timeout")
        tag = self.active_model()
        if tag is None or tag not in BY_TAG:
            raise ProviderFailure(FailureCategory.UNAVAILABLE, "no_local_model")
        body = build_body(request, tag)
        try:
            payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
        except UnicodeError:
            raise ProviderFailure(
                FailureCategory.POLICY_BLOCKED, "invalid_request_text"
            ) from None
        if len(payload) > MAX_REQUEST_BYTES:
            raise ProviderFailure(FailureCategory.POLICY_BLOCKED, "request_too_large")
        try:
            with _client(self._transport, timeout_seconds) as client:
                response = client.post(
                    "/api/chat",
                    content=payload,
                    headers={"Content-Type": "application/json"},
                )
        except httpx.TimeoutException:
            raise ProviderFailure(FailureCategory.TIMEOUT, "timeout") from None
        except Exception:
            raise ProviderFailure(
                FailureCategory.UNAVAILABLE, "request_failed"
            ) from None
        if response.status_code != 200:
            raise ProviderFailure(FailureCategory.UNAVAILABLE, "local_server_error")
        if len(response.content) > MAX_RESPONSE_BYTES:
            raise ProviderFailure(
                FailureCategory.INVALID_RESPONSE, "response_too_large"
            )
        # The router checks the planned model id; the catalog tag actually
        # used is reported by ``active_model()`` (Settings → Local AI).
        self.last_model = tag
        return parse(response.content, LOCAL_MODEL_SENTINEL)

    def propose_app_action(
        self, text: str, apps: list[str], places: list[str]
    ) -> dict[str, Any] | None:
        """Ask the local model to PROPOSE one app action for ``text``.

        The answer is data only (a tool name and arguments, enums limited to
        the owner's allowed apps and places). Sam's trusted router validates
        it and the PermissionEngine decides; nothing here executes.
        """

        tag = self.tool_model()
        if tag is None or not apps and not places:
            return None
        tools: list[dict[str, Any]] = []
        if apps:
            tools.append(
                _tool("open_application", "Open an allowed Mac app.", "app", apps)
            )
        if places:
            tools.append(
                _tool("open_place", "Open a named folder in Finder.", "place", places)
            )
        tools.append(
            {
                "type": "function",
                "function": {
                    "name": "open_url",
                    "description": "Open a web page (http or https) in the browser.",
                    "parameters": {
                        "type": "object",
                        "properties": {"url": {"type": "string"}},
                        "required": ["url"],
                    },
                },
            }
        )
        body = {
            "model": tag,
            "messages": [{"role": "user", "content": text[:300]}],
            "tools": tools,
            "stream": False,
            "keep_alive": "5m",
            "options": {"temperature": 0, "num_predict": 128},
        }
        if BY_TAG[tag].thinking:
            body["think"] = False
        try:
            with _client(self._transport, 30.0) as client:
                response = client.post("/api/chat", json=body)
            calls = response.json()["message"].get("tool_calls") or []
        except Exception:
            return None
        if not 1 <= len(calls) <= 2 or not all(isinstance(c, dict) for c in calls):
            return None
        functions = [c.get("function") or {} for c in calls]
        if len(functions) == 2:
            # "Open the Sam project in VS Code" often comes back as one app
            # call plus one place call: combine into ONE proposal (data only;
            # Sam's router validates both halves). Anything else is dropped.
            by_name = {f.get("name"): f.get("arguments") for f in functions}
            app, place = by_name.get("open_application"), by_name.get("open_place")
            if not (isinstance(app, dict) and isinstance(place, dict)):
                return None
            return {
                "name": "open_place",
                "arguments": {"place": place.get("place"), "app": app.get("app")},
            }
        name, arguments = functions[0].get("name"), functions[0].get("arguments")
        if name not in ("open_application", "open_place", "open_url"):
            return None
        return {
            "name": name,
            "arguments": arguments if isinstance(arguments, dict) else {},
        }


def _tool(name: str, description: str, field: str, values: list[str]) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": {field: {"type": "string", "enum": values[:200]}},
                "required": [field],
            },
        },
    }


def build_body(request: ModelRequest, tag: str) -> dict[str, Any]:
    if any(m.role is MessageRole.TOOL for m in request.messages):
        raise ProviderFailure(FailureCategory.POLICY_BLOCKED, "unsupported_role")
    if not any(m.role is MessageRole.USER for m in request.messages):
        raise ProviderFailure(FailureCategory.POLICY_BLOCKED, "empty_request")
    body: dict[str, Any] = {
        "model": tag,
        "messages": [
            {"role": m.role.value, "content": m.content} for m in request.messages
        ],
        "stream": False,
        "keep_alive": "5m",
        "options": {"num_predict": request.max_output_tokens, "num_ctx": 8192},
    }
    if BY_TAG[tag].thinking:
        body["think"] = False  # conversational latency; no hidden reasoning text
    return body


def parse(raw: bytes, tag: str) -> ProviderOutput:
    try:
        data = json.loads(raw)
        message = data["message"]
        text = message["content"]
    except Exception:
        raise ProviderFailure(FailureCategory.INVALID_RESPONSE, "malformed") from None
    if not isinstance(text, str) or not text.strip():
        raise ProviderFailure(FailureCategory.INVALID_RESPONSE, "empty")
    if message.get("tool_calls"):
        # Never requested; never honored.
        raise ProviderFailure(FailureCategory.INVALID_RESPONSE, "unexpected_tool_call")
    usage = None
    prompt, output = data.get("prompt_eval_count"), data.get("eval_count")
    if isinstance(prompt, int) and isinstance(output, int):
        usage = UsageMetadata(input_tokens=prompt, output_tokens=output)
    return ProviderOutput(
        text=text.strip()[:MAX_RESULT_CHARS], model_id=tag, usage=usage
    )


__all__ = ["LOCAL_MODEL_SENTINEL", "OllamaLocalProvider", "build_body", "parse"]
