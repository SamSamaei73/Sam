# Local image generation (Local Creative Mode)

## Architecture

```
"Create an image of …" / Create → Image
  → CDI intent local_image.generate (LOCAL_IMAGE_GENERATION)
  → ImageService: Local Creative Mode ON? model installed?
  → policy.check (length, sizes, steps, seed, hard boundary)
  → ImageGenerationProvider = LocalImageRuntime (mflux, on device)
  → PNG in <Sam data>/media/images + one History entry (no prompt)
```

Types: `ImageGenerationRequest`, `ImageGenerationResult`, `ImageModel`
(`sam.imagegen.models`); `ImageModelRegistry` (`registry.py`);
`LocalImageRuntime` (`runtime.py`); `ImageService` / `ImageGenerationProvider`
(`service.py`). Routes: `/desktop/v1/images`, `/images/generate`,
`/images/action`, `/images/data` (owner-bound, closed inputs).

## Runtime choice (Apple Silicon, 24 GB)

| | mflux (MLX) | ComfyUI | Draw Things |
|---|---|---|---|
| Install | one pip package, wheels only | git + PyTorch + nodes | App Store GUI app |
| Metal | native MLX | PyTorch MPS (generic) | hand-tuned Metal |
| API for Sam | fixed CLI, no server | HTTP server on a port | limited HTTP API, GUI-first |
| Startup | per-generation process | long-running server | app must run |
| Disk (runtime) | ~1–2 GB | 5 GB+ | app bundle |
| Models | Z-Image, FLUX.2, Qwen-Image… | everything | many |

**Chosen: mflux 0.25.0 (MIT)**: native MLX, a small surface Sam can call with
a fixed argv, nothing listening on a port, no custom nodes or remote code.

## Model

| Field | Value |
|---|---|
| Name | Z-Image Turbo (4-bit, MLX) |
| Source | `filipstrand/Z-Image-Turbo-mflux-4bit` |
| Revision | `b3a8f31115a11f2f9e2fa0bfbc8d78dcc3e6568b` (pinned) |
| Size | 5.91 GB download; ~8 GB RAM at 1024² |
| License | Apache-2.0 per the upstream card; the quantized mirror's card says it inherits the Tongyi Qianwen license, so review before commercial use |
| Files | weights, configs and tokenizer only (`allow_patterns`); a repository containing `.py`/`.so` files is rejected |

Install (owner-started, size shown first): private venv →
`pip install --only-binary=:all: mflux==0.25.0` → `snapshot_download` of the
pinned revision → size + SHA-256 manifest (checked by size at each start).

## Local Creative Mode

An owner setting (`image.creative_mode`, default **off**), visible in
Create → Image. It is never switched by a model, a prompt or another
provider's refusal, and a refusal elsewhere never routes a request here.
Generation runs with `HF_HUB_OFFLINE=1` and a minimal environment: on-device
only. Sam's hard boundary (no sexualised depictions of minors, no
non-consensual intimate imagery) is enforced in trusted code in every mode.
Generated images are files; they can't grant or trigger any permission.

## Storage and History

`<Sam data>/media/images/<id>.png` + `<id>.json` (prompt, size, seed: used for
Regenerate). Save As copies to `~/Pictures/Sam`. History shows "Generated image ·
<model> · on device" with the time; prompts never go into History or the
security audit.
