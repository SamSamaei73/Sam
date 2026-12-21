"""ImageGenerationProvider + the owner's image gallery (Create → Image).

Flow: request → CDI / Create → Image → Local Creative Mode must be ON (an
owner setting, never switched by a model, prompt or refusal) → policy check
→ local generator (on device) → PNG in Sam's own media folder → one History
entry ("Generated image", model, time; the prompt is NOT written to History
or the security audit).

Generated media lives in ``<Sam data>/media/images``: ``<id>.png`` plus a
small ``<id>.json`` sidecar (prompt, model, size, seed) used for
Regenerate. "Save As" copies to ``~/Pictures/Sam``; "Delete" removes both
files.
"""

from __future__ import annotations

import base64
import contextlib
import json
import re
import secrets
import shutil
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from sam.imagegen import policy
from sam.imagegen.models import (
    RESOLUTIONS,
    ImageGenerationRequest,
    ImageGenerationResult,
    ImageModel,
)
from sam.imagegen.registry import ImageModelRegistry
from sam.imagegen.runtime import LocalImageRuntime

IMAGE_ID = re.compile(r"^img-[0-9a-f]{16}$")
MAX_GALLERY = 200


class ImageGenerationProvider(Protocol):
    """Anything that turns a validated request into a PNG at ``output``.
    Only on-device providers are registered."""

    on_device: bool

    def generate(
        self, model: ImageModel, request: ImageGenerationRequest, output: Path
    ) -> str | None: ...

    def cancel(self) -> bool: ...


@dataclass
class ImageRecord:
    image_id: str
    model: str
    width: int
    height: int
    seed: int
    created_at: str
    seconds: float
    prompt: str


@dataclass
class _Current:
    image_id: str
    started: float
    request: ImageGenerationRequest
    state: str = "running"
    reason: str | None = None


class ImageService:
    def __init__(
        self,
        media_dir: Path,
        *,
        runtime: LocalImageRuntime | None = None,
        registry: ImageModelRegistry | None = None,
        settings: Callable[[str], str | None] = lambda _k: None,
        set_setting: Callable[[str, str], None] | None = None,
        record: Callable[..., Any] | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        pictures_dir: Path | None = None,
    ) -> None:
        self.media = media_dir
        self.runtime = runtime or LocalImageRuntime()
        self.registry = registry or ImageModelRegistry()
        self.settings = settings
        self._set = set_setting
        self._record = record
        self.clock = clock
        self.pictures = pictures_dir or Path.home() / "Pictures" / "Sam"
        self._lock = threading.Lock()
        self.current: _Current | None = None
        self.last_result: ImageGenerationResult | None = None
        self.on_device = True

    # ------------------------------------------------------ owner config

    @property
    def model(self) -> ImageModel:
        return self.registry.default

    def creative_mode(self) -> bool:
        return self.settings("image.creative_mode") == "on"

    def set_creative_mode(self, on: bool) -> None:
        """Owner-only (bridge route). Never called by a model or a refusal."""

        if self._set is not None:
            self._set("image.creative_mode", "on" if on else "off")
        self._log("Local Creative Mode " + ("turned on" if on else "turned off"))

    def resolution(self) -> tuple[int, int]:
        return RESOLUTIONS.get(
            self.settings("image.resolution") or "1024x1024", (1024, 1024)
        )

    def ready(self) -> bool:
        return self.runtime.state(self.model) == "ready"

    def availability(self) -> str | None:
        """None when generation can run now; else the precise reason."""

        if not self.creative_mode():
            return "creative_mode_off"
        if not self.ready():
            return "model_not_installed"
        return None

    # ----------------------------------------------------------- generate

    def generate(
        self, request: ImageGenerationRequest, *, wait: bool = False
    ) -> ImageGenerationResult:
        reason = self.availability()
        if reason is not None:
            return ImageGenerationResult("not_available", reason=reason)
        reason = policy.check(request)
        if reason is not None:
            status = "denied" if reason == "prohibited_content" else "failed"
            return ImageGenerationResult(status, reason=reason)  # type: ignore[arg-type]
        if request.seed is None:
            request = ImageGenerationRequest(
                request.prompt.strip(),
                request.width,
                request.height,
                request.steps,
                secrets.randbelow(policy.MAX_SEED),
            )
        with self._lock:
            if self.current is not None and self.current.state == "running":
                return ImageGenerationResult("failed", reason="busy")
            image_id = "img-" + secrets.token_hex(8)
            self.current = _Current(image_id, time.monotonic(), request)
        thread = threading.Thread(
            target=self._run, args=(self.current,), name="sam-image", daemon=True
        )
        thread.start()
        if wait:
            thread.join()
            return self.last_result or ImageGenerationResult("failed")
        return ImageGenerationResult(
            "running",
            image_id=image_id,
            model=self.model.name,
            width=request.width,
            height=request.height,
            seed=request.seed,
        )

    def _run(self, current: _Current) -> None:
        self.media.mkdir(parents=True, exist_ok=True, mode=0o700)
        output = self.media / f"{current.image_id}.png"
        reason = self.runtime.generate(self.model, current.request, output)
        seconds = round(time.monotonic() - current.started, 1)
        request = current.request
        if reason is None:
            record = ImageRecord(
                current.image_id,
                self.model.name,
                request.width,
                request.height,
                int(request.seed or 0),
                self.clock().isoformat(timespec="seconds"),
                seconds,
                request.prompt,
            )
            (self.media / f"{current.image_id}.json").write_text(
                json.dumps(asdict(record))
            )
            current.state = "done"
            self.last_result = ImageGenerationResult(
                "success", current.image_id, self.model.name,
                request.width, request.height, request.seed, seconds,
            )  # fmt: skip
            # History: what happened, which local model, when. Not the prompt.
            self._log(f"Generated image · {self.model.name} · on device", "completed")
            self._prune()
        else:
            with contextlib.suppress(OSError):
                output.unlink()
            current.state = "cancelled" if reason == "cancelled" else "failed"
            current.reason = reason
            self.last_result = ImageGenerationResult(
                "cancelled" if reason == "cancelled" else "failed", reason=reason
            )
            self._log(
                "Image generation "
                + ("stopped" if reason == "cancelled" else "failed"),
                "cancelled" if reason == "cancelled" else "failed",
            )

    def cancel(self) -> bool:
        stopped = self.runtime.cancel()
        if stopped and self.current is not None:
            self.current.state = "cancelled"
        return stopped

    # ------------------------------------------------------------ gallery

    def gallery(self) -> list[ImageRecord]:
        records: list[ImageRecord] = []
        if not self.media.is_dir():
            return records
        for sidecar in self.media.glob("img-*.json"):
            try:
                data = json.loads(sidecar.read_text())
                record = ImageRecord(**data)
            except (OSError, ValueError, TypeError):
                continue
            if (self.media / f"{record.image_id}.png").is_file():
                records.append(record)
        records.sort(key=lambda r: r.created_at, reverse=True)
        return records

    def latest(self) -> ImageRecord | None:
        items = self.gallery()
        return items[0] if items else None

    def path(self, image_id: str) -> Path | None:
        if not IMAGE_ID.match(image_id):
            return None
        path = self.media / f"{image_id}.png"
        return path if path.is_file() else None

    def data_url(self, image_id: str) -> str | None:
        path = self.path(image_id)
        if path is None:
            return None
        return "data:image/png;base64," + base64.b64encode(path.read_bytes()).decode()

    def delete(self, image_id: str) -> bool:
        path = self.path(image_id)
        if path is None:
            return False
        path.unlink()
        with contextlib.suppress(OSError):
            (self.media / f"{image_id}.json").unlink()
        self._log("Deleted a generated image", "completed")
        return True

    def save_as(self, image_id: str) -> Path | None:
        """Copy to ``~/Pictures/Sam`` (an explicit, owner-visible place)."""

        path = self.path(image_id)
        if path is None:
            return None
        self.pictures.mkdir(parents=True, exist_ok=True)
        stamp = self.clock().strftime("%Y-%m-%d %H.%M.%S")
        target = self.pictures / f"Sam image {stamp}.png"
        n = 2
        while target.exists():
            target = self.pictures / f"Sam image {stamp} ({n}).png"
            n += 1
        shutil.copyfile(path, target)
        self._log("Saved a generated image to Pictures/Sam", "completed")
        return target

    def regenerate(self, image_id: str) -> ImageGenerationResult:
        if not IMAGE_ID.match(image_id):
            return ImageGenerationResult("failed", reason="not_found")
        try:
            data = json.loads((self.media / f"{image_id}.json").read_text())
        except (OSError, ValueError):
            return ImageGenerationResult("failed", reason="not_found")
        return self.generate(
            ImageGenerationRequest(str(data["prompt"]), data["width"], data["height"])
        )

    def _prune(self) -> None:
        for record in self.gallery()[MAX_GALLERY:]:
            for suffix in (".png", ".json"):
                with contextlib.suppress(OSError):
                    (self.media / f"{record.image_id}{suffix}").unlink()

    def _log(self, summary: str, outcome: str = "changed") -> None:
        if self._record is not None:
            self._record("image", summary, outcome)


__all__ = ["IMAGE_ID", "ImageGenerationProvider", "ImageRecord", "ImageService"]
