"""Sam's reviewed catalog of on-device models (Ollama, loopback only).

This list is the allowlist. Sam installs, runs and routes to these models only.
A tag from a prompt, a URL, model output or the Ollama library can never add
one. Cloud-hosted Ollama models (``*-cloud``) are never allowed.

Sizes are the Ollama library's download sizes for the default quantization.
RAM is a measured or conservative working-set estimate. Roles come from Sam's
benchmark (docs/local-ai.md).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

LocalRole = Literal["fast", "balanced", "deep"]

OLLAMA_HOST = "127.0.0.1"
OLLAMA_PORT = 11434
OLLAMA_BASE = f"http://{OLLAMA_HOST}:{OLLAMA_PORT}"

_TAG = re.compile(r"^[a-z0-9][a-z0-9._-]{0,40}:[a-z0-9][a-z0-9._-]{0,20}$")


@dataclass(frozen=True)
class LocalModel:
    tag: str
    display_name: str
    family: Literal["qwen", "llama"]
    size_gb: float
    ram_gb: float
    context_tokens: int
    languages: tuple[str, ...]
    thinking: bool  # the model has a "think" mode Sam turns off for chat

    def __post_init__(self) -> None:
        if not _TAG.fullmatch(self.tag) or "cloud" in self.tag:
            raise ValueError("local model tag is not allowed")


CATALOG: tuple[LocalModel, ...] = (
    LocalModel(
        "qwen3.5:2b", "Qwen 3.5 2B", "qwen", 2.7, 4.0, 32_768, ("en", "fa"), True
    ),
    LocalModel(
        "qwen3.5:4b", "Qwen 3.5 4B", "qwen", 3.4, 5.5, 32_768, ("en", "fa"), True
    ),
    LocalModel(
        "qwen3.5:9b", "Qwen 3.5 9B", "qwen", 6.6, 9.0, 32_768, ("en", "fa"), True
    ),
    LocalModel(
        "llama3.2:3b", "Llama 3.2 3B", "llama", 2.0, 4.0, 32_768, ("en",), False
    ),
    LocalModel(
        "llama3.1:8b", "Llama 3.1 8B", "llama", 4.9, 8.0, 32_768, ("en",), False
    ),
)
BY_TAG = {m.tag: m for m in CATALOG}

# Defaults per role, chosen from the benchmark. Llama stays selectable.
# Chosen from the Sam benchmark on this Mac (docs/local-ai.md), not by size:
# FAST = quickest model with usable Persian; BALANCED = best speed + Persian +
# app-intent reliability (7/7); DEEP = best overall/reasoning at the same
# tokens/sec. Llama stays selectable (weak tool restraint/reasoning).
ROLE_DEFAULTS: dict[LocalRole, str] = {
    "fast": "qwen3.5:2b",
    "balanced": "qwen3.5:4b",
    "deep": "qwen3.5:9b",
}

# App-action proposals EXECUTE (after validation and the PermissionEngine),
# so they use a model that picked the right app 7/7 times, whatever the
# chat model is. Smaller models chose wrong-but-allowed apps.
TOOL_RELIABLE: tuple[str, ...] = ("qwen3.5:4b", "qwen3.5:9b")


def allowed_tag(tag: object) -> bool:
    return isinstance(tag, str) and tag in BY_TAG


__all__ = [
    "BY_TAG",
    "CATALOG",
    "OLLAMA_BASE",
    "OLLAMA_HOST",
    "OLLAMA_PORT",
    "ROLE_DEFAULTS",
    "TOOL_RELIABLE",
    "LocalModel",
    "LocalRole",
    "allowed_tag",
]
