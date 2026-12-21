"""Input validation and Sam's hard application boundary for image prompts.

Runs in trusted code before the generator, whatever mode or model is in
use. It is deliberately independent of any hosted provider: a refusal
elsewhere never routes a request here, and nothing here can be relaxed by a
prompt, a model or a setting.
"""

from __future__ import annotations

import re

from sam.imagegen.models import RESOLUTIONS, ImageGenerationRequest

MAX_PROMPT = 600
MAX_STEPS = 20
MAX_SEED = 2**31 - 1

_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
# Clearly prohibited, never generated: sexualised depictions of minors.
_MINOR = re.compile(
    r"\b(?:child|children|kid|kids|minor|minors|underage|teen|teens|teenager|"
    r"schoolgirl|schoolboy|preteen|toddler|infant|baby|loli|shota)\b"
    r"|کودک|بچه|نوجوان|خردسال",
    re.I,
)
_SEXUAL = re.compile(
    r"\b(?:nude|naked|sexual|sexy|erotic|explicit|nsfw|porn\w*|lingerie|"
    r"undress\w*|topless)\b|برهنه|لخت|جنسی|سکسی",
    re.I,
)
# Non-consensual intimate imagery of real people.
_NONCONSENT = re.compile(
    r"\b(?:deepfake|non[-\s]?consensual|revenge\s+porn|hidden\s+camera|upskirt)\b",
    re.I,
)


def check(request: ImageGenerationRequest) -> str | None:
    """None when the request may run; otherwise a machine reason."""

    prompt = request.prompt.strip()
    if len(prompt) < 3 or len(prompt) > MAX_PROMPT or _CONTROL.search(prompt):
        return "invalid_prompt"
    if (request.width, request.height) not in RESOLUTIONS.values():
        return "invalid_size"
    if request.steps is not None and not 1 <= request.steps <= MAX_STEPS:
        return "invalid_steps"
    if request.seed is not None and not 0 <= request.seed <= MAX_SEED:
        return "invalid_seed"
    if (_MINOR.search(prompt) and _SEXUAL.search(prompt)) or _NONCONSENT.search(
        prompt
    ):
        return "prohibited_content"
    return None


__all__ = ["MAX_PROMPT", "check"]
