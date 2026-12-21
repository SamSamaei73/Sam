"""Create → Image: the owner's on-device image controls (owner-bound routes).

No route accepts a URL, a file path, a model name or a command: the model
comes from the reviewed ``ImageModelRegistry``, the runtime is Sam's pinned
install, and image ids are validated. Local Creative Mode is a trusted owner
setting; a model, a prompt or another provider's refusal can never switch it.
"""

from __future__ import annotations

import shutil
import time
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from sam.desktop.runtime import DesktopRuntime
from sam.desktop.security import owner_bridge_runtime
from sam.imagegen.models import RESOLUTIONS, ImageGenerationRequest
from sam.imagegen.policy import MAX_PROMPT
from sam.imagegen.runtime import MFLUX_VERSION

router = APIRouter(prefix="/desktop/v1", tags=["desktop-images"])
_owner_runtime = Depends(owner_bridge_runtime)
_ID = r"^img-[0-9a-f]{16}$"


class _Request(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ImageGenerateRequest(_Request):
    prompt: str = Field(min_length=3, max_length=MAX_PROMPT)
    resolution: Literal[
        "1024x1024", "768x768", "1024x768", "768x1024", "512x512"
    ] | None = None
    regenerate_of: str | None = Field(default=None, pattern=_ID)


class ImageActionRequest(_Request):
    action: Literal[
        "delete", "save", "cancel", "install", "remove_model",
        "creative_on", "creative_off",
    ]  # fmt: skip
    image_id: str | None = Field(default=None, pattern=_ID)


class ImageDataRequest(_Request):
    image_id: str = Field(pattern=_ID)


class ImageItem(BaseModel):
    image_id: str
    model: str
    width: int
    height: int
    created_at: str
    seconds: float
    prompt: str


class ImageModelInfo(BaseModel):
    model_id: str
    name: str
    version: str
    license: str
    license_note: str
    size_gb: float
    ram_gb: float
    source: str
    revision: str
    capabilities: list[str]


class ImagesStatus(BaseModel):
    available: bool
    on_device: bool = True
    creative_mode: bool = False
    runtime: Literal["not_installed", "installing", "ready", "error"] = "not_installed"
    runtime_name: str = "mflux (MLX)"
    runtime_version: str = MFLUX_VERSION
    install_step: str | None = None
    install_progress: float | None = None
    install_error: str | None = None
    model: ImageModelInfo | None = None
    resolution: str = "1024x1024"
    job: Literal["idle", "running", "done", "failed", "cancelled"] = "idle"
    job_image_id: str | None = None
    job_seconds: float | None = None
    job_reason: str | None = None
    free_disk_gb: float | None = None
    images: list[ImageItem] = []
    saved_to: str | None = None
    message: str | None = None


class ImageData(BaseModel):
    image_id: str
    data_url: str | None = None


def _status(runtime: DesktopRuntime, **extra: object) -> ImagesStatus:
    images = runtime.images
    if images is None:
        return ImagesStatus(available=False)
    model = images.model
    job = images.runtime.job
    current = images.current
    state = images.runtime.state(model)
    root = images.runtime.root
    free = shutil.disk_usage(root if root.exists() else Path.home()).free
    width, height = images.resolution()
    return ImagesStatus(
        available=True,
        creative_mode=images.creative_mode(),
        runtime=state,
        install_step=job.step if job.state == "running" else None,
        install_progress=job.progress() if job.state == "running" else None,
        install_error=job.error if job.state == "error" else None,
        model=ImageModelInfo(
            model_id=model.model_id,
            name=model.name,
            version=model.version,
            license=model.license,
            license_note=model.license_note,
            size_gb=round(model.size_bytes / 1e9, 2),
            ram_gb=model.ram_gb,
            source=model.source,
            revision=model.revision,
            capabilities=list(model.capabilities),
        ),
        resolution=f"{width}x{height}",
        job=(
            "idle"
            if current is None
            else "done"
            if current.state == "done"
            else current.state  # type: ignore[arg-type]
        ),
        job_image_id=current.image_id if current else None,
        job_seconds=(
            round(time.monotonic() - current.started, 1)
            if current is not None and current.state == "running"
            else None
        ),
        job_reason=current.reason if current else None,
        free_disk_gb=round(free / 1e9, 1),
        images=[
            ImageItem(
                image_id=r.image_id,
                model=r.model,
                width=r.width,
                height=r.height,
                created_at=r.created_at,
                seconds=r.seconds,
                prompt=r.prompt,
            )
            for r in images.gallery()[:60]
        ],
        **extra,  # type: ignore[arg-type]
    )


@router.post("/images", response_model=ImagesStatus)
def images_status(runtime: DesktopRuntime = _owner_runtime) -> ImagesStatus:
    return _status(runtime)


_MESSAGES = {
    "creative_mode_off": "Turn on Local Creative Mode first.",
    "model_not_installed": "Install the on-device image model first.",
    "prohibited_content": "Sam won't create that image.",
    "invalid_prompt": "Describe the image in up to 600 characters.",
    "busy": "An image is already being created.",
    "not_found": "That image no longer exists.",
}


@router.post("/images/generate", response_model=ImagesStatus)
def images_generate(
    payload: ImageGenerateRequest, runtime: DesktopRuntime = _owner_runtime
) -> ImagesStatus:
    images = runtime.images
    if images is None:
        return ImagesStatus(available=False)
    if payload.resolution is not None:
        runtime.owner_settings.set_choice("image.resolution", payload.resolution)
    if payload.regenerate_of is not None:
        result = images.regenerate(payload.regenerate_of)
    else:
        width, height = RESOLUTIONS[payload.resolution or "1024x1024"]
        if payload.resolution is None:
            width, height = images.resolution()
        result = images.generate(ImageGenerationRequest(payload.prompt, width, height))
    message = None if result.status == "running" else _MESSAGES.get(result.reason or "")
    return _status(runtime, message=message)


@router.post("/images/action", response_model=ImagesStatus)
def images_action(
    payload: ImageActionRequest, runtime: DesktopRuntime = _owner_runtime
) -> ImagesStatus:
    images = runtime.images
    if images is None:
        return ImagesStatus(available=False)
    action, image_id = payload.action, payload.image_id
    saved: str | None = None
    message: str | None = None
    if action == "creative_on":
        images.set_creative_mode(True)
    elif action == "creative_off":
        images.set_creative_mode(False)
    elif action == "install":
        # Owner-started download of the pinned runtime + model (size shown
        # in the UI before this button is enabled).
        images.runtime.install(images.model)
        runtime.activity.add("image", f"Installing {images.model.name}", "started")
    elif action == "remove_model":
        images.runtime.remove(images.model)
        runtime.activity.add("image", f"Removed {images.model.name}", "completed")
    elif action == "cancel":
        images.cancel()
    elif image_id is None:
        message = _MESSAGES["not_found"]
    elif action == "delete":
        if not images.delete(image_id):
            message = _MESSAGES["not_found"]
    elif action == "save":
        target = images.save_as(image_id)
        if target is None:
            message = _MESSAGES["not_found"]
        else:
            saved = str(target)
    return _status(runtime, saved_to=saved, message=message)


@router.post("/images/data", response_model=ImageData)
def images_data(
    payload: ImageDataRequest, runtime: DesktopRuntime = _owner_runtime
) -> ImageData:
    images = runtime.images
    url = images.data_url(payload.image_id) if images is not None else None
    return ImageData(image_id=payload.image_id, data_url=url)


__all__ = ["router"]
