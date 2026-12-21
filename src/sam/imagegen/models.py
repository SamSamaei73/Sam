"""Image generation value types: the request, the result, a model entry."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

ImageStatus = Literal[
    "success", "failed", "denied", "not_available", "cancelled", "running"
]

RESOLUTIONS: dict[str, tuple[int, int]] = {
    "1024x1024": (1024, 1024),
    "768x768": (768, 768),
    "1024x768": (1024, 768),
    "768x1024": (768, 1024),
    "512x512": (512, 512),
}


@dataclass(frozen=True)
class ImageModel:
    """Reviewed catalog metadata, shown to the owner BEFORE any download."""

    model_id: str
    name: str
    version: str
    license: str
    license_note: str
    size_bytes: int
    ram_gb: float
    capabilities: tuple[str, ...]
    source: str  # Hugging Face repository
    revision: str  # pinned commit (content-addressed)
    base_model: str  # mflux --base-model
    default_steps: int
    allow_patterns: tuple[str, ...]


@dataclass(frozen=True)
class ImageGenerationRequest:
    prompt: str
    width: int = 1024
    height: int = 1024
    steps: int | None = None
    seed: int | None = None


@dataclass(frozen=True)
class ImageGenerationResult:
    status: ImageStatus
    image_id: str | None = None
    model: str | None = None
    width: int | None = None
    height: int | None = None
    seed: int | None = None
    seconds: float | None = None
    reason: str | None = None
    detail: dict[str, str] = field(default_factory=dict)


__all__ = [
    "RESOLUTIONS",
    "ImageGenerationRequest",
    "ImageGenerationResult",
    "ImageModel",
    "ImageStatus",
]
