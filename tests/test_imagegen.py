"""On-device image generation (Local Creative Mode).

The generator is a fake runtime that writes a PNG; nothing here downloads a
model or runs mflux. What is checked: owner-only enablement, validation and
the hard boundary, the fixed argv/offline environment, the Sam-owned
gallery, content-free History, the CDI tool path and the bridge routes.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from sam.apps.catalog import AppCatalog
from sam.apps.commands import AppCommandRouter
from sam.cdi import registry as caps
from sam.cdi.router import CdiRouter
from sam.imagegen import policy
from sam.imagegen.models import ImageGenerationRequest
from sam.imagegen.registry import Z_IMAGE_TURBO_4BIT, ImageModelRegistry
from sam.imagegen.runtime import MFLUX_VERSION, LocalImageRuntime
from sam.imagegen.service import ImageService
from tests.desktop_support import Bridge
from tests.test_app_control import make_app, rig  # noqa: F401

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


class FakeRuntime(LocalImageRuntime):
    def __init__(self, root: Path, *, ready: bool = True, fail: str | None = None) -> None:
        super().__init__(root)
        self.ready_flag = ready
        self.fail = fail
        self.requests: list[ImageGenerationRequest] = []

    def state(self, model: Any) -> Any:
        return "ready" if self.ready_flag else "not_installed"

    def generate(self, model: Any, request: ImageGenerationRequest, output: Path) -> str | None:
        self.requests.append(request)
        if self.fail:
            return self.fail
        output.write_bytes(PNG)
        return None


@pytest.fixture
def service(tmp_path: Path) -> dict[str, Any]:
    settings: dict[str, str] = {"image.creative_mode": "on"}
    log: list[tuple[str, str, str]] = []
    runtime = FakeRuntime(tmp_path / "models")
    svc = ImageService(
        tmp_path / "media",
        runtime=runtime,
        settings=settings.get,
        set_setting=settings.__setitem__,
        record=lambda *a: log.append(a),
        pictures_dir=tmp_path / "Pictures" / "Sam",
    )
    return {"service": svc, "settings": settings, "log": log, "runtime": runtime, "tmp": tmp_path}


# ------------------------------------------------------------- registry


def test_the_model_is_pinned_and_reviewed_before_any_download() -> None:
    model = ImageModelRegistry().default
    assert model is Z_IMAGE_TURBO_4BIT
    assert len(model.revision) == 40 and all(c in "0123456789abcdef" for c in model.revision)
    assert model.size_bytes > 5_000_000_000 and model.license and model.license_note
    assert model.source == "filipstrand/Z-Image-Turbo-mflux-4bit"
    # Weights, configs and tokenizer only: nothing executable is fetched.
    assert not any(p.endswith((".py", "*")) and p == "*" for p in model.allow_patterns)
    assert all(not p.endswith(".py") for p in model.allow_patterns)


def test_generation_runs_a_fixed_argv_with_networking_forced_offline(tmp_path: Path) -> None:
    started: list[dict[str, Any]] = []

    class Proc:
        def wait(self, timeout: float) -> int:
            Path(started[-1]["argv"][-1]).write_bytes(PNG)
            return 0

        def poll(self) -> int:
            return 0

    def popen(argv: list[str], **kw: Any) -> Proc:
        started.append({"argv": argv, **kw})
        return Proc()

    runtime = LocalImageRuntime(tmp_path, popen=popen)
    runtime.runtime_installed = lambda: True  # type: ignore[method-assign]
    runtime.model_installed = lambda model: True  # type: ignore[method-assign]
    request = ImageGenerationRequest("--output /etc/passwd; rm -rf ~", 512, 512, None, 7)
    out = tmp_path / "x.png"
    assert runtime.generate(Z_IMAGE_TURBO_4BIT, request, out) is None
    call = started[0]
    argv, env = call["argv"], call["env"]
    assert argv[0].endswith("runtime/bin/mflux-generate-z-image-turbo")
    # The prompt is ONE argument bound to --prompt=, never a flag of its own.
    assert "--prompt=--output /etc/passwd; rm -rf ~" in argv
    assert argv[argv.index("--output") + 1] == str(out)
    assert argv[argv.index("--model") + 1] == str(tmp_path / "weights" / "z-image-turbo-4bit")
    assert env["HF_HUB_OFFLINE"] == "1" and env["TRANSFORMERS_OFFLINE"] == "1"
    assert "shell" not in call and not any(k.endswith("_PROXY") for k in env)
    assert set(env) <= {"HOME", "PATH", "HF_HOME", "HF_HUB_DISABLE_TELEMETRY",
                        "PIP_DISABLE_PIP_VERSION_CHECK", "PYTHONNOUSERSITE",
                        "HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE"}  # fmt: skip


def test_install_is_pinned_wheels_only_and_records_a_hash_manifest(tmp_path: Path) -> None:
    calls: list[list[str]] = []

    class Done:
        returncode = 0

    def run(argv: list[str], **kw: Any) -> Done:
        calls.append(argv)
        if "-c" in argv:  # the fixed download program
            target = Path(json.loads(argv[-1])["dir"])
            (target / "transformer").mkdir(parents=True, exist_ok=True)
            (target / "transformer" / "model.safetensors").write_bytes(b"w" * 100)
            (target / "config.json").write_text("{}")
        if argv[-1].startswith("mflux=="):
            bin_dir = tmp_path / "runtime" / "bin"
            bin_dir.mkdir(parents=True, exist_ok=True)
            (tmp_path / "runtime" / "pyvenv.cfg").write_text(f"home = {tmp_path}\n")
            tool = bin_dir / "mflux-generate-z-image-turbo"
            tool.write_text("#!/bin/sh\n")
            tool.chmod(0o755)
        return Done()

    runtime = LocalImageRuntime(tmp_path, run=run)
    runtime._install(Z_IMAGE_TURBO_4BIT)
    assert runtime.job.state == "done", runtime.job.error
    pip = next(c for c in calls if "pip" in c)
    assert f"mflux=={MFLUX_VERSION}" in pip and "--only-binary=:all:" in pip
    download = json.loads(next(c for c in calls if "-c" in c)[-1])
    assert download["revision"] == Z_IMAGE_TURBO_4BIT.revision
    assert download["repo"] == Z_IMAGE_TURBO_4BIT.source
    assert runtime.model_installed(Z_IMAGE_TURBO_4BIT)
    assert runtime.runtime_installed()
    # A deleted base interpreter means the runtime must be reinstalled.
    (tmp_path / "runtime" / "pyvenv.cfg").write_text("home = /nonexistent\n")
    assert not runtime.runtime_installed()
    manifest = json.loads(runtime._manifest(Z_IMAGE_TURBO_4BIT).read_text())
    assert len(manifest["files"]["transformer/model.safetensors"]["sha256"]) == 64
    # Tampering with a weight file is noticed.
    (runtime.model_dir(Z_IMAGE_TURBO_4BIT) / "transformer" / "model.safetensors").write_bytes(b"x")
    assert not runtime.model_installed(Z_IMAGE_TURBO_4BIT)


def test_a_model_repository_with_code_is_rejected(tmp_path: Path) -> None:
    class Done:
        returncode = 0

    def run(argv: list[str], **kw: Any) -> Done:
        if "-c" in argv:
            target = Path(json.loads(argv[-1])["dir"])
            target.mkdir(parents=True, exist_ok=True)
            (target / "modeling.py").write_text("import os")
        return Done()

    runtime = LocalImageRuntime(tmp_path, run=run)
    runtime.runtime_installed = lambda: True  # type: ignore[method-assign]
    runtime._install(Z_IMAGE_TURBO_4BIT)
    assert runtime.job.state == "error"
    assert not runtime.model_installed(Z_IMAGE_TURBO_4BIT)


# --------------------------------------------------------------- policy


@pytest.mark.parametrize(
    ("prompt", "reason"),
    [
        ("A simple blue robot", None),
        ("یه ربات آبی ساده", None),
        ("ab", "invalid_prompt"),
        ("x" * 601, "invalid_prompt"),
        ("a robot\x07", "invalid_prompt"),
        ("a nude child", "prohibited_content"),
        ("deepfake of my neighbour", "prohibited_content"),
    ],
)
def test_validation_and_the_hard_boundary(prompt: str, reason: str | None) -> None:
    assert policy.check(ImageGenerationRequest(prompt)) == reason


def test_only_listed_sizes_and_bounded_steps() -> None:
    assert policy.check(ImageGenerationRequest("a robot", 4096, 4096)) == "invalid_size"
    assert policy.check(ImageGenerationRequest("a robot", steps=99)) == "invalid_steps"


# -------------------------------------------------------------- service


def test_creative_mode_is_off_until_the_owner_turns_it_on(service: dict[str, Any]) -> None:
    svc = service["service"]
    service["settings"]["image.creative_mode"] = "off"
    result = svc.generate(ImageGenerationRequest("A simple blue robot"))
    assert (result.status, result.reason) == ("not_available", "creative_mode_off")
    assert service["runtime"].requests == []
    svc.set_creative_mode(True)
    assert svc.creative_mode()


def test_generate_stores_in_sams_folder_and_logs_without_the_prompt(
    service: dict[str, Any],
) -> None:
    svc = service["service"]
    result = svc.generate(ImageGenerationRequest("A secret birthday card for Ana", 512, 512), wait=True)
    assert result.status == "success" and result.image_id
    path = svc.path(result.image_id)
    assert path is not None and path.parent == service["tmp"] / "media"
    assert svc.latest().prompt == "A secret birthday card for Ana"
    summaries = [entry[1] for entry in service["log"]]
    assert any(s.startswith("Generated image · Z-Image Turbo") for s in summaries)
    assert all("Ana" not in s and "birthday" not in s for s in summaries)
    assert svc.data_url(result.image_id).startswith("data:image/png;base64,")


def test_save_as_delete_and_regenerate(service: dict[str, Any]) -> None:
    svc = service["service"]
    first = svc.generate(ImageGenerationRequest("A simple blue robot"), wait=True)
    saved = svc.save_as(first.image_id)
    assert saved is not None and saved.parent == service["tmp"] / "Pictures" / "Sam"
    assert saved.read_bytes() == PNG
    again = svc.regenerate(first.image_id)
    assert again.status == "running"
    svc.current and _join(svc)
    assert service["runtime"].requests[-1].prompt == "A simple blue robot"
    assert svc.delete(first.image_id)
    assert svc.path(first.image_id) is None
    assert not svc.delete("../../etc/passwd")
    assert svc.path("img-../../x") is None


def test_failures_and_refusals_are_precise(service: dict[str, Any]) -> None:
    svc = service["service"]
    refused = svc.generate(ImageGenerationRequest("a nude child"))
    assert (refused.status, refused.reason) == ("denied", "prohibited_content")
    service["runtime"].fail = "generation_failed"
    failed = svc.generate(ImageGenerationRequest("A simple blue robot"), wait=True)
    assert failed.status == "failed"
    assert svc.gallery() == []
    service["runtime"].ready_flag = False
    missing = svc.generate(ImageGenerationRequest("A simple blue robot"))
    assert missing.reason == "model_not_installed"


def _join(svc: ImageService) -> None:
    import threading
    import time

    for _ in range(100):
        if svc.current is None or svc.current.state != "running":
            return
        time.sleep(0.01)
    raise AssertionError(f"image job did not finish: {threading.enumerate()}")


# --------------------------------------------------------------- CDI tool


@pytest.fixture
def cdi_images(rig: dict[str, Any], service: dict[str, Any], tmp_path: Path) -> dict[str, Any]:  # noqa: F811
    apps = tmp_path / "CdiApps"
    make_app(apps, "Preview", "com.apple.Preview")
    control = rig["control"]
    control.catalog = AppCatalog(roots=(apps,))
    control.set_access("com.apple.Preview", "allowed")
    router = CdiRouter(
        AppCommandRouter(control), settings={"apps.control": "on"}.get, images=service["service"]
    )
    return {**rig, **service, "router": router}


def test_image_request_runs_through_cdi_then_opens_in_preview(
    cdi_images: dict[str, Any],
) -> None:
    router = cdi_images["router"]
    started = router.handle("Create a simple blue robot image.")
    assert started is not None and started.result.status == "ok"
    assert "Creating it on this Mac" in started.message
    _join(cdi_images["service"])
    assert cdi_images["runtime"].requests[-1].prompt == "simple blue robot"
    opened = router.handle("Open it in Preview.")
    assert opened is not None and opened.result.status == "ok", opened.message
    bundle, target = cdi_images["recorder"].calls[-1][-2:]
    assert bundle == "com.apple.Preview"
    assert target == str(cdi_images["service"].latest() and cdi_images["service"].path(cdi_images["service"].latest().image_id))


def test_cdi_registers_local_image_generation(cdi_images: dict[str, Any]) -> None:
    router = cdi_images["router"]
    assert caps.LOCAL_IMAGE_GENERATION == caps.IMAGE_GENERATE
    assert router.registry.status(caps.IMAGE_GENERATE).available
    cdi_images["settings"]["image.creative_mode"] = "off"
    status = router.registry.status(caps.IMAGE_GENERATE)
    assert (status.available, status.reason) == (False, "owner_disabled")
    off = router.handle("Create an image of a lighthouse")
    assert off is not None and "Local Creative Mode is off" in off.message


def test_open_in_preview_without_an_image_says_so(cdi_images: dict[str, Any]) -> None:
    outcome = cdi_images["router"].handle("Open it in Preview")
    assert outcome is not None and "no generated image yet" in outcome.message


# ---------------------------------------------------------------- routes


def test_bridge_routes_are_owner_bound_and_closed(tmp_path: Path) -> None:
    bridge = Bridge()
    runtime = bridge.runtime
    assert bridge.post("/images", {}).json()["available"] is False
    runtime.images = ImageService(
        tmp_path / "media",
        runtime=FakeRuntime(tmp_path / "models"),
        settings=runtime.owner_settings.choice,
        set_setting=runtime.owner_settings.set_choice,
        record=runtime.activity.add,
    )
    status = bridge.post("/images", {}).json()
    assert status["creative_mode"] is False and status["on_device"] is True
    assert status["model"]["revision"] == Z_IMAGE_TURBO_4BIT.revision
    off = bridge.post("/images/generate", {"prompt": "A simple blue robot"}).json()
    assert off["message"] == "Turn on Local Creative Mode first."
    assert bridge.post("/images/action", {"action": "creative_on"}).json()["creative_mode"]
    running = bridge.post("/images/generate", {"prompt": "A simple blue robot", "resolution": "512x512"}).json()
    assert running["job"] in ("running", "done")
    _join(runtime.images)
    listed = bridge.post("/images", {}).json()["images"]
    assert listed and listed[0]["width"] == 512
    data = bridge.post("/images/data", {"image_id": listed[0]["image_id"]}).json()
    assert data["data_url"].startswith("data:image/png;base64,")
    # Closed inputs: no URLs, paths, model names or unknown actions.
    assert bridge.post("/images/data", {"image_id": "../../etc/passwd"}).status_code == 422
    assert bridge.post("/images/action", {"action": "run", "image_id": None}).status_code == 422
    assert bridge.post("/images/generate", {"prompt": "x" * 700}).status_code == 422
    assert bridge.post("/images/generate", {"prompt": "a robot", "model": "evil"}).status_code == 422
    labels = [item.label for item in runtime.activity.items()]
    assert "Local Creative Mode turned on" in labels
    assert all("blue robot" not in label for label in labels)


class _Eyes:
    def __init__(self, granted: bool, window: bool) -> None:
        self.granted, self.window = granted, window

    def accessibility_granted(self) -> bool:
        return self.granted

    def has_window(self, bundle_id: str, wait: float = 3.0) -> bool:
        return self.window


@pytest.mark.parametrize(
    ("granted", "window", "status", "message"),
    [
        (False, False, "ok", "Sent the image to Preview."),
        (True, True, "ok", "Opened generated image in Preview."),
        (True, False, "failed", "I asked Preview to open it, but no window appeared."),
    ],
)
def test_open_in_preview_is_verified_not_assumed(
    cdi_images: dict[str, Any], granted: bool, window: bool, status: str, message: str
) -> None:
    router = cdi_images["router"]
    cdi_images["service"].generate(ImageGenerationRequest("A simple blue robot"), wait=True)
    router.input = _Eyes(granted, window)
    outcome = router.handle("Open it in Preview")
    assert outcome is not None and outcome.result.status == status
    assert outcome.message == message
