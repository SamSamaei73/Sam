"""LocalImageRuntime: Sam-managed mflux (MLX) on this Mac.

Chosen runtime: **mflux** (MIT), a native MLX port of current open image
models for Apple Silicon. One pip package, a fixed CLI, Metal through MLX,
no server to keep running, nothing listening on a port.

What Sam does, and only when the owner starts it in Create → Image:

* **Install:** a private virtual environment in Sam's folder, then
  ``pip install mflux==<pinned>`` with ``--only-binary=:all:`` (wheels only,
  so no package build code runs).
* **Download the model:** exactly the pinned repository revision from the
  ``ImageModelRegistry`` (weights/configs only), then record a size + SHA-256
  manifest. No URL, prompt or response can change what is downloaded.
* **Generate:** one fixed program with a fixed argument list (no shell); the
  prompt is a single ``--prompt=`` argument. The process runs with networking
  libraries forced offline (``HF_HUB_OFFLINE=1``), a minimal environment and
  Sam's own model folder: generation is on-device only.

Nothing here grants a permission, and the image model's output is a PNG file,
never a command.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import shutil
import subprocess  # nosec B404 - fixed absolute binaries, no shell
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from sam.imagegen.models import ImageGenerationRequest, ImageModel

MFLUX_VERSION = "0.25.0"
GENERATE_TIMEOUT = 15 * 60
_PATH = "/usr/bin:/bin:/usr/sbin:/sbin"
# Fixed download program: the pinned revision, the allow-list, a local dir.
_DOWNLOAD = (
    "import sys, json\n"
    "from huggingface_hub import snapshot_download\n"
    "a = json.loads(sys.argv[1])\n"
    "snapshot_download(repo_id=a['repo'], revision=a['revision'],"
    " local_dir=a['dir'], allow_patterns=a['patterns'])\n"
)

RuntimeState = Literal["not_installed", "installing", "ready", "error"]


def default_root() -> Path:
    return Path.home() / "Library" / "Application Support" / "Sam" / "models" / "image"


@dataclass
class _Job:
    state: Literal["idle", "running", "done", "error"] = "idle"
    step: str = ""
    completed: int = 0
    total: int = 0
    error: str | None = None
    started: float = field(default_factory=time.monotonic)

    def progress(self) -> float | None:
        if not self.total:
            return None
        return round(min(self.completed / self.total, 1.0), 3)


class LocalImageRuntime:
    def __init__(
        self,
        root: Path | None = None,
        *,
        python: str | None = None,
        run: Callable[..., Any] = subprocess.run,
        popen: Callable[..., Any] = subprocess.Popen,
    ) -> None:
        self.root = root or default_root()
        self._python = python or sys.executable
        self._run = run
        self._popen = popen
        self._lock = threading.Lock()
        self._process: Any | None = None
        self.job = _Job()

    # ------------------------------------------------------------ paths

    @property
    def venv(self) -> Path:
        return self.root / "runtime"

    @property
    def generator(self) -> Path:
        return self.venv / "bin" / "mflux-generate-z-image-turbo"

    def model_dir(self, model: ImageModel) -> Path:
        return self.root / "weights" / model.model_id

    def _manifest(self, model: ImageModel) -> Path:
        return self.root / "weights" / f"{model.model_id}.manifest.json"

    def runtime_installed(self) -> bool:
        """The CLI exists AND the interpreter the environment was built on
        still exists (moving or deleting it breaks the environment)."""

        if not (self.generator.is_file() and os.access(self.generator, os.X_OK)):
            return False
        try:
            cfg = (self.venv / "pyvenv.cfg").read_text()
        except OSError:
            return False
        for line in cfg.splitlines():
            key, _, value = line.partition("=")
            if key.strip() == "home":
                return Path(value.strip()).is_dir()
        return False

    def model_installed(self, model: ImageModel) -> bool:
        """The manifest exists and every recorded file still has its size
        (the full SHA-256 is checked at install time)."""

        try:
            manifest = json.loads(self._manifest(model).read_text())
        except (OSError, ValueError):
            return False
        if manifest.get("revision") != model.revision:
            return False
        base = self.model_dir(model)
        files = manifest.get("files", {})
        return bool(files) and all(
            (base / rel).is_file() and (base / rel).stat().st_size == meta["size"]
            for rel, meta in files.items()
        )

    def state(self, model: ImageModel) -> RuntimeState:
        if self.job.state == "running":
            return "installing"
        if self.runtime_installed() and self.model_installed(model):
            return "ready"
        return "error" if self.job.state == "error" else "not_installed"

    def disk_used(self) -> int:
        total = 0
        for path in self.root.rglob("*"):
            with contextlib.suppress(OSError):
                if path.is_file() and not path.is_symlink():
                    total += path.stat().st_size
        return total

    # --------------------------------------------------------- install

    def install(self, model: ImageModel) -> bool:
        """Owner-started: venv + pinned mflux + pinned model. Background."""

        with self._lock:
            if self.job.state == "running":
                return False
            self.job = _Job(state="running", step="runtime", total=model.size_bytes)
        thread = threading.Thread(
            target=self._install, args=(model,), name="sam-image-install", daemon=True
        )
        thread.start()
        return True

    def _env(self) -> dict[str, str]:
        return {
            "HOME": str(Path.home()),
            "PATH": _PATH,
            "HF_HOME": str(self.root / "hf"),
            "HF_HUB_DISABLE_TELEMETRY": "1",
            "PIP_DISABLE_PIP_VERSION_CHECK": "1",
            "PYTHONNOUSERSITE": "1",
        }

    def _install(self, model: ImageModel) -> None:
        try:
            self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
            if not self.runtime_installed():
                self._step(
                    [self._python, "-I", "-m", "venv", "--clear", str(self.venv)], 300
                )
                self._step(
                    [
                        str(self.venv / "bin" / "python"), "-I", "-m", "pip",
                        "install", "--no-input", "--only-binary=:all:",
                        f"mflux=={MFLUX_VERSION}",
                    ],
                    1800,
                )  # fmt: skip
            if not self.model_installed(model):
                self.job.step = "model"
                target = self.model_dir(model)
                target.mkdir(parents=True, exist_ok=True, mode=0o700)
                watcher = threading.Thread(
                    target=self._watch, args=(target,), daemon=True
                )
                watcher.start()
                args = json.dumps(
                    {
                        "repo": model.source,
                        "revision": model.revision,
                        "dir": str(target),
                        "patterns": list(model.allow_patterns),
                    }
                )
                self._step(
                    [str(self.venv / "bin" / "python"), "-I", "-c", _DOWNLOAD, args],
                    6 * 3600,
                )
                self.job.step = "verify"
                self._write_manifest(model)
            self.job.state = "done"
            self.job.step = "ready"
        except Exception as exc:  # reported to the owner as a code, not a trace
            self.job.state = "error"
            self.job.error = type(exc).__name__

    def _step(self, argv: list[str], timeout: int) -> None:
        done = self._run(
            argv,
            capture_output=True,
            timeout=timeout,
            check=False,
            env=self._env(),
            cwd=str(self.root),
        )
        if getattr(done, "returncode", 1) != 0:
            raise RuntimeError("install_step_failed")

    def _watch(self, target: Path) -> None:
        while self.job.state == "running" and self.job.step == "model":
            total = 0
            for path in target.rglob("*"):
                with contextlib.suppress(OSError):
                    if path.is_file():
                        total += path.stat().st_size
            self.job.completed = total
            time.sleep(1.0)

    def _write_manifest(self, model: ImageModel) -> None:
        base = self.model_dir(model)
        files: dict[str, dict[str, Any]] = {}
        for path in sorted(base.rglob("*")):
            if not path.is_file() or ".cache" in path.parts:
                continue
            if path.suffix in (".py", ".pyc", ".so", ".dylib", ".sh"):
                raise RuntimeError("unexpected_code_file")
            digest = hashlib.sha256()
            with path.open("rb") as handle:
                for chunk in iter(lambda: handle.read(1 << 20), b""):
                    digest.update(chunk)
            files[str(path.relative_to(base))] = {
                "size": path.stat().st_size,
                "sha256": digest.hexdigest(),
            }
        self._manifest(model).write_text(
            json.dumps(
                {"source": model.source, "revision": model.revision, "files": files},
                indent=1,
            )
        )

    def remove(self, model: ImageModel) -> None:
        """Owner-started: delete the model weights (the runtime stays)."""

        with contextlib.suppress(OSError):
            self._manifest(model).unlink()
        target = self.model_dir(model)
        if target.is_dir() and target.resolve().is_relative_to(self.root.resolve()):
            shutil.rmtree(target)

    # -------------------------------------------------------- generate

    def argv(
        self, model: ImageModel, request: ImageGenerationRequest, output: Path
    ) -> list[str]:
        steps = request.steps or model.default_steps
        return [
            str(self.generator),
            "--model", str(self.model_dir(model)),
            "--base-model", model.base_model,
            f"--prompt={request.prompt.strip()}",
            "--width", str(int(request.width)),
            "--height", str(int(request.height)),
            "--steps", str(int(steps)),
            "--seed", str(int(request.seed or 0)),
            "--output", str(output),
        ]  # fmt: skip

    def generate(
        self, model: ImageModel, request: ImageGenerationRequest, output: Path
    ) -> str | None:
        """Run one generation to ``output``. None on success, else a reason."""

        if not (self.runtime_installed() and self.model_installed(model)):
            return "not_installed"
        env = {**self._env(), "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1"}
        with self._lock:
            if self._process is not None and self._process.poll() is None:
                return "busy"
            self._process = self._popen(
                self.argv(model, request, output),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL,
                env=env,
                cwd=str(self.root),
            )
            process = self._process
        try:
            code = process.wait(timeout=GENERATE_TIMEOUT)
        except subprocess.TimeoutExpired:
            process.kill()
            return "timeout"
        finally:
            with self._lock:
                self._process = None
        if code != 0:
            return "cancelled" if code < 0 else "generation_failed"
        return None if output.is_file() else "generation_failed"

    def cancel(self) -> bool:
        with self._lock:
            process = self._process
        if process is None or process.poll() is not None:
            return False
        process.terminate()
        return True


__all__ = ["MFLUX_VERSION", "LocalImageRuntime", "default_root"]
