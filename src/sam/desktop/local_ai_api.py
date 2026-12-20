"""Settings → AI Models → Local AI: the owner's on-device model controls.

Owner-bound bridge routes only. Every model is from Sam's reviewed catalog;
no route accepts a URL, a file or a free-form model name. Changing the routing
mode is a trusted owner setting: a refusal, a prompt or model output can never
change it. The local model grants nothing and its output never executes.
"""

from __future__ import annotations

import shutil
import time
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict

from sam.desktop.runtime import DesktopRuntime
from sam.desktop.security import owner_bridge_runtime
from sam.local_ai.runtime import OLLAMA_VERSION
from sam.models.local_catalog import BY_TAG, CATALOG, ROLE_DEFAULTS
from sam.models.models import ModelRequest, ProviderId
from sam.models.providers.ollama import LOCAL_MODEL_SENTINEL, OllamaLocalProvider

router = APIRouter(prefix="/desktop/v1", tags=["desktop-local-ai"])
_owner_runtime = Depends(owner_bridge_runtime)

RoutingMode = Literal["auto", "cloud_best", "local_private", "offline_only"]
ModelTag = Literal[
    "qwen3.5:2b", "qwen3.5:4b", "qwen3.5:9b", "llama3.2:3b", "llama3.1:8b"
]


class _Request(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class LocalModeRequest(_Request):
    mode: RoutingMode


class LocalModelRequest(_Request):
    action: Literal["install", "remove", "default"]
    tag: ModelTag


class LocalModelInfo(BaseModel):
    tag: str
    display_name: str
    family: str
    size_gb: float
    ram_gb: float
    context_tokens: int
    languages: list[str]
    roles: list[str]
    state: Literal["installed", "not_installed", "installing", "error"]
    progress: float | None = None
    selected: bool = False
    in_use: bool = False


class LocalAIStatus(BaseModel):
    available: bool
    runtime: Literal["not_installed", "installing", "stopped", "running", "error"]
    runtime_name: str = "Ollama"
    runtime_version: str = OLLAMA_VERSION
    install_progress: float | None = None
    mode: RoutingMode
    on_device: bool
    active_model: str | None = None
    chosen_model: str = "auto"
    free_disk_gb: float | None = None
    memory_gb: float | None = None
    models: list[LocalModelInfo] = []


class LocalTestResult(BaseModel):
    status: Literal["ok", "failed"]
    reply: str | None = None
    model: str | None = None
    seconds: float | None = None
    cloud_calls: int = 0
    reason_code: str | None = None


def _mode(runtime: DesktopRuntime) -> RoutingMode:
    value = runtime.owner_settings.choice("model.routing_mode")
    if value == "cloud_best":
        return "cloud_best"
    if value == "local_private":
        return "local_private"
    if value == "offline_only":
        return "offline_only"
    return "auto"


def on_device(runtime: DesktopRuntime) -> bool:
    return _mode(runtime) in ("local_private", "offline_only")


def _provider(runtime: DesktopRuntime) -> OllamaLocalProvider | None:
    router = runtime.model_router
    adapter = router.provider_object(ProviderId.OLLAMA_LOCAL) if router else None
    return adapter if isinstance(adapter, OllamaLocalProvider) else None


def _memory_gb() -> float | None:
    try:
        import os

        return round(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 1e9, 1)
    except (ValueError, OSError, AttributeError):
        return None


def _status(runtime: DesktopRuntime) -> LocalAIStatus:
    local = runtime.local_ai
    mode = _mode(runtime)
    if local is None:
        return LocalAIStatus(
            available=False,
            runtime="not_installed",
            mode=mode,
            on_device=on_device(runtime),
        )
    state = local.state()
    installed = local.installed_models() if state == "running" else {}
    provider = _provider(runtime)
    active = provider.active_model() if provider and state == "running" else None
    chosen = runtime.owner_settings.choice("model.local_model") or "auto"
    roles: dict[str, list[str]] = {
        tag: [str(r) for r, t in ROLE_DEFAULTS.items() if t == tag] for tag in BY_TAG
    }
    models = []
    for m in CATALOG:
        job = local.model_jobs.get(m.tag)
        model_state: Literal["installed", "not_installed", "installing", "error"] = (
            "installing"
            if job is not None and job.state == "running"
            else "installed"
            if m.tag in installed
            else "error"
            if job is not None and job.state == "error"
            else "not_installed"
        )
        models.append(
            LocalModelInfo(
                tag=m.tag,
                display_name=m.display_name,
                family=m.family,
                size_gb=round(installed[m.tag] / 1e9, 1)
                if m.tag in installed
                else m.size_gb,
                ram_gb=m.ram_gb,
                context_tokens=m.context_tokens,
                languages=list(m.languages),
                roles=roles[m.tag],
                state=model_state,
                progress=job.progress() if job is not None else None,
                selected=chosen == m.tag,
                in_use=active == m.tag,
            )
        )
    try:
        free = round(shutil.disk_usage(local.root.parent).free / 1e9, 1)
    except OSError:
        free = None
    return LocalAIStatus(
        available=True,
        runtime=state,
        install_progress=local.install_job.progress(),
        mode=mode,
        on_device=on_device(runtime),
        active_model=active,
        chosen_model=chosen,
        free_disk_gb=free,
        memory_gb=_memory_gb(),
        models=models,
    )


@router.post("/local-ai", response_model=LocalAIStatus)
def local_ai_status(runtime: DesktopRuntime = _owner_runtime) -> LocalAIStatus:
    return _status(runtime)


@router.post("/local-ai/install", response_model=LocalAIStatus)
def local_ai_install(runtime: DesktopRuntime = _owner_runtime) -> LocalAIStatus:
    """Owner-started: install the pinned runtime, or start it if installed."""

    local = runtime.local_ai
    if local is not None:
        if local.installed():
            local.start()
        else:
            local.install_runtime()
        runtime.activity.add("models", "Local AI runtime", local.state())
    return _status(runtime)


@router.post("/local-ai/model", response_model=LocalAIStatus)
def local_ai_model(
    payload: LocalModelRequest, runtime: DesktopRuntime = _owner_runtime
) -> LocalAIStatus:
    local = runtime.local_ai
    if local is None:
        return _status(runtime)
    if payload.action == "install":
        if local.start():
            local.pull(payload.tag)
    elif payload.action == "remove":
        local.remove(payload.tag)
        if runtime.owner_settings.choice("model.local_model") == payload.tag:
            runtime.owner_settings.set_choice("model.local_model", None)
    else:
        runtime.owner_settings.set_choice("model.local_model", payload.tag)
    provider = _provider(runtime)
    if provider is not None:
        provider.installed_models(refresh=True)
    runtime.activity.add("models", f"Local model {payload.action}", payload.tag)
    return _status(runtime)


@router.post("/local-ai/mode", response_model=LocalAIStatus)
def local_ai_mode(
    payload: LocalModeRequest, runtime: DesktopRuntime = _owner_runtime
) -> LocalAIStatus:
    runtime.owner_settings.set_choice(
        "model.routing_mode", None if payload.mode == "auto" else payload.mode
    )
    if payload.mode in ("local_private", "offline_only") and runtime.local_ai:
        runtime.local_ai.start()
    runtime.activity.add("models", "AI routing mode", payload.mode)
    return _status(runtime)


@router.post("/local-ai/test", response_model=LocalTestResult)
def local_ai_test(runtime: DesktopRuntime = _owner_runtime) -> LocalTestResult:
    """A fixed prompt to the on-device model only: no cloud provider is used."""

    from sam.agent.models import Message, MessageRole

    provider = _provider(runtime)
    if provider is None or runtime.local_ai is None or not runtime.local_ai.start():
        return LocalTestResult(status="failed", reason_code="local_ai_unavailable")
    started = time.monotonic()
    try:
        output = provider.complete(
            ModelRequest(
                request_id="local-test",
                messages=(
                    Message(
                        role=MessageRole.USER, content="Reply with exactly: LOCAL OK"
                    ),
                ),
                max_output_tokens=16,
            ),
            model_id=LOCAL_MODEL_SENTINEL,
            timeout_seconds=120,
        )
    except Exception:
        return LocalTestResult(status="failed", reason_code="local_model_failed")
    return LocalTestResult(
        status="ok",
        reply=output.text[:200],
        model=provider.last_model,
        seconds=round(time.monotonic() - started, 2),
    )


__all__ = ["on_device", "router"]
