"""ImageModelRegistry: the reviewed, pinned image models Sam may install.

No route, prompt or model output can add an entry or point Sam at a URL:
the owner picks from this list, sees the size and license first, and Sam
downloads exactly the pinned revision. Weights are data (safetensors);
nothing in a model repository is ever executed.
"""

from __future__ import annotations

from sam.imagegen.models import ImageModel

Z_IMAGE_TURBO_4BIT = ImageModel(
    model_id="z-image-turbo-4bit",
    name="Z-Image Turbo (4-bit, MLX)",
    version="Turbo 6B, mflux 4-bit quantization",
    license="Apache-2.0 (upstream Tongyi-MAI/Z-Image-Turbo)",
    license_note=(
        "The upstream model card lists Apache-2.0; the quantized mirror's card "
        "says it inherits the Tongyi Qianwen license. Review both before "
        "commercial use."
    ),
    size_bytes=5_910_000_000,
    ram_gb=8.0,
    capabilities=("text_to_image", "english", "chinese_text_rendering"),
    source="filipstrand/Z-Image-Turbo-mflux-4bit",
    revision="b3a8f31115a11f2f9e2fa0bfbc8d78dcc3e6568b",
    base_model="z-image-turbo",
    default_steps=9,
    # Weights, configs and tokenizer only: no example images, no code.
    allow_patterns=(
        "text_encoder/*",
        "tokenizer/*",
        "transformer/*",
        "vae/*",
        "*.json",
    ),
)


class ImageModelRegistry:
    def __init__(self, models: tuple[ImageModel, ...] = (Z_IMAGE_TURBO_4BIT,)) -> None:
        self._models = {m.model_id: m for m in models}

    def get(self, model_id: str) -> ImageModel | None:
        return self._models.get(model_id)

    def all(self) -> list[ImageModel]:
        return list(self._models.values())

    @property
    def default(self) -> ImageModel:
        return next(iter(self._models.values()))


__all__ = ["Z_IMAGE_TURBO_4BIT", "ImageModelRegistry"]
