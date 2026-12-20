"""Sam-managed on-device AI runtime: a LOCAL Ollama server.

What Sam does, and only when the owner starts it from Settings → AI Models →
Local AI:

* **Install the runtime:** download ONE pinned Ollama release from GitHub. Sam
  verifies its SHA-256 against a value in this file, extracts it safely, and
  checks the Developer ID signature before ever running it. The release can't
  be changed by a URL, a prompt or a response.
* **Run it:** ``ollama serve`` bound to 127.0.0.1:11434, with cloud models
  disabled (``OLLAMA_NO_CLOUD=1``), a minimal environment and Sam's own model
  folder. No shell is involved.
* **Install or remove models:** catalog models only
  (``sam.models.local_catalog``), through the local server's API.

Nothing here grants a permission. The local model is not a security boundary.
Its text output is never executed.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import shutil
import subprocess
import tarfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import httpx

from sam.models.local_catalog import BY_TAG, OLLAMA_BASE, OLLAMA_HOST, OLLAMA_PORT

OLLAMA_VERSION = "0.40.25"
OLLAMA_URL = (
    f"https://github.com/ollama/ollama/releases/download/v{OLLAMA_VERSION}/"
    "ollama-darwin.tgz"
)
OLLAMA_SHA256 = "156f23311c9c6fe4c103f9f8dcbb9333856993d670991ab77205cfe23eadd988"
OLLAMA_MAX_BYTES = 400_000_000
OLLAMA_TEAM_ID = "3MU9H2V9Y9"  # Developer ID of the official release
_PATH = "/usr/bin:/bin:/usr/sbin:/sbin"

RuntimeState = Literal["not_installed", "installing", "stopped", "running", "error"]


def default_root() -> Path:
    return Path.home() / "Library" / "Application Support" / "Sam" / "models" / "ollama"


@dataclass
class _Job:
    state: Literal["idle", "running", "done", "error"] = "idle"
    completed: int = 0
    total: int = 0
    error: str | None = None
    updated: float = field(default_factory=time.monotonic)

    def progress(self) -> float | None:
        return round(self.completed / self.total, 3) if self.total else None


class LocalAIRuntime:
    def __init__(
        self,
        root: Path | None = None,
        *,
        transport: httpx.BaseTransport | None = None,
        download_transport: httpx.BaseTransport | None = None,
        popen: Callable[..., Any] = subprocess.Popen,
        verify_signature: Callable[[Path], bool] | None = None,
    ) -> None:
        self.root = root or default_root()
        self._transport = transport
        self._download_transport = download_transport
        self._popen = popen
        self._verify = verify_signature or _codesign_ok
        self._lock = threading.Lock()
        self._process: Any | None = None
        self.install_job = _Job()
        self.model_jobs: dict[str, _Job] = {}

    # ------------------------------------------------------------ paths

    @property
    def binary(self) -> Path:
        return self.root / "bin" / "ollama"

    @property
    def models_dir(self) -> Path:
        return self.root / "models"

    def installed(self) -> bool:
        return self.binary.is_file() and os.access(self.binary, os.X_OK)

    # --------------------------------------------------------- server

    def _client(self, timeout: float = 2.0) -> httpx.Client:
        return httpx.Client(
            base_url=OLLAMA_BASE,
            transport=self._transport,
            timeout=httpx.Timeout(timeout),
            trust_env=False,
            follow_redirects=False,
        )

    def running(self) -> bool:
        try:
            with self._client(1.0) as client:
                return client.get("/api/version").status_code == 200
        except Exception:
            return False

    def state(self) -> RuntimeState:
        if self.install_job.state == "running":
            return "installing"
        if not self.installed():
            return "error" if self.install_job.state == "error" else "not_installed"
        return "running" if self.running() else "stopped"

    def start(self) -> bool:
        """Start ``ollama serve`` on loopback if it isn't running. No shell."""

        if self.running():
            return True
        if not self.installed() or not self._verify(self.binary):
            return False
        with self._lock:
            if self._process is not None and self._process.poll() is None:
                return True
            self.models_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
            env = {
                "HOME": str(Path.home()),
                "PATH": _PATH,
                "OLLAMA_HOST": f"{OLLAMA_HOST}:{OLLAMA_PORT}",
                "OLLAMA_MODELS": str(self.models_dir),
                "OLLAMA_NO_CLOUD": "1",
                "OLLAMA_KEEP_ALIVE": "5m",
                "OLLAMA_ORIGINS": "",
            }
            log = (self.root / "serve.log").open("ab")
            try:
                self._process = self._popen(
                    [str(self.binary), "serve"],
                    env=env,
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=log,
                    close_fds=True,
                    start_new_session=True,
                )
            finally:
                log.close()
        for _ in range(40):
            if self.running():
                return True
            time.sleep(0.25)
        return False

    def stop(self) -> None:
        with self._lock:
            process, self._process = self._process, None
        if process is not None and process.poll() is None:
            process.terminate()
            with contextlib.suppress(Exception):
                process.wait(timeout=5)

    # ---------------------------------------------------- runtime install

    def install_runtime(self) -> bool:
        """Owner-started: download, verify and extract the pinned release."""

        with self._lock:
            if self.install_job.state == "running":
                return False
            self.install_job = _Job(state="running")
        threading.Thread(
            target=self._install, name="sam-local-ai-install", daemon=True
        ).start()
        return True

    def _install(self) -> None:
        job = self.install_job
        staging = self.root.parent / ".ollama-staging"
        try:
            shutil.rmtree(staging, ignore_errors=True)
            staging.mkdir(parents=True, mode=0o700)
            archive = staging / "ollama-darwin.tgz"
            digest = hashlib.sha256()
            with (
                httpx.Client(
                    transport=self._download_transport,
                    timeout=httpx.Timeout(60.0),
                    trust_env=False,
                    follow_redirects=True,  # GitHub release assets redirect to its CDN
                ) as client,
                client.stream("GET", OLLAMA_URL) as response,
            ):
                if response.status_code != 200:
                    raise RuntimeError("download_failed")
                job.total = int(response.headers.get("content-length") or 0)
                with archive.open("wb") as out:
                    for chunk in response.iter_bytes(1 << 20):
                        job.completed += len(chunk)
                        if job.completed > OLLAMA_MAX_BYTES:
                            raise RuntimeError("download_too_large")
                        digest.update(chunk)
                        out.write(chunk)
            if digest.hexdigest() != OLLAMA_SHA256:
                raise RuntimeError("checksum_mismatch")
            target = staging / "bin"
            _safe_extract(archive, target)
            archive.unlink()
            binary = target / "ollama"
            if not binary.is_file() or not self._verify(binary):
                raise RuntimeError("signature_invalid")
            (self.root).mkdir(parents=True, exist_ok=True, mode=0o700)
            shutil.rmtree(self.root / "bin", ignore_errors=True)
            target.rename(self.root / "bin")
            job.state = "done"
        except Exception as error:
            job.state = "error"
            job.error = str(error) if str(error).isidentifier() else "install_failed"
        finally:
            shutil.rmtree(staging, ignore_errors=True)

    # ------------------------------------------------------------- models

    def installed_models(self) -> dict[str, int]:
        """Catalog models installed in the local server, with their size."""

        try:
            with self._client() as client:
                data = client.get("/api/tags").json()
        except Exception:
            return {}
        out: dict[str, int] = {}
        for item in data.get("models", []):
            name, size = item.get("name"), item.get("size")
            if name in BY_TAG and isinstance(size, int):
                out[name] = size
        return out

    def pull(self, tag: str) -> bool:
        """Owner-started install of ONE catalog model (never a URL or file)."""

        if tag not in BY_TAG or not self.running():
            return False
        with self._lock:
            current = self.model_jobs.get(tag)
            if current is not None and current.state == "running":
                return False
            job = self.model_jobs[tag] = _Job(state="running")
        threading.Thread(
            target=self._pull, args=(tag, job), name="sam-local-ai-pull", daemon=True
        ).start()
        return True

    def _pull(self, tag: str, job: _Job) -> None:
        try:
            with (
                self._client(600.0) as client,
                client.stream(
                    "POST", "/api/pull", json={"model": tag, "stream": True}
                ) as response,
            ):
                for line in response.iter_lines():
                    if not line:
                        continue
                    event = json.loads(line)
                    if "error" in event:
                        raise RuntimeError("pull_failed")
                    if isinstance(event.get("total"), int):
                        job.total = event["total"]
                        job.completed = int(event.get("completed") or 0)
                    if event.get("status") == "success":
                        job.state = "done"
            if job.state != "done":
                raise RuntimeError("pull_incomplete")
        except Exception:
            job.state = "error"
            job.error = "pull_failed"

    def remove(self, tag: str) -> bool:
        if tag not in BY_TAG:
            return False
        try:
            with self._client(30.0) as client:
                response = client.request("DELETE", "/api/delete", json={"model": tag})
            self.model_jobs.pop(tag, None)
            return response.status_code == 200
        except Exception:
            return False


def _safe_extract(archive: Path, target: Path) -> None:
    """Extract regular files and directories only, all inside ``target``."""

    target.mkdir(parents=True, mode=0o700)
    root = target.resolve()
    with tarfile.open(archive, "r:gz") as tar:
        for member in tar.getmembers():
            path = (target / member.name).resolve()
            if not str(path).startswith(str(root) + os.sep) and path != root:
                raise RuntimeError("unsafe_archive")
            if member.issym() or member.islnk():
                link = (path.parent / member.linkname).resolve()
                if not str(link).startswith(str(root) + os.sep):
                    raise RuntimeError("unsafe_archive")
            elif not (member.isfile() or member.isdir()):
                raise RuntimeError("unsafe_archive")
        tar.extractall(target, filter="data")


def _codesign_ok(binary: Path) -> bool:
    """The official release's Developer ID signature, checked by macOS."""

    try:
        verify = subprocess.run(
            ["/usr/bin/codesign", "--verify", "--strict", str(binary)],
            capture_output=True,
            timeout=30,
            check=False,
        )
        if verify.returncode != 0:
            return False
        info = subprocess.run(
            ["/usr/bin/codesign", "-dv", "--verbose=2", str(binary)],
            capture_output=True,
            timeout=30,
            check=False,
            text=True,
        )
        return f"TeamIdentifier={OLLAMA_TEAM_ID}" in info.stderr
    except Exception:
        return False


__all__ = [
    "OLLAMA_SHA256",
    "OLLAMA_URL",
    "OLLAMA_VERSION",
    "LocalAIRuntime",
    "default_root",
]
