"""On-device screen understanding for CDI ("Click the search field").

One bounded capture of the frontmost ALLOWED app's window is sent only to
the LOCAL Ollama vision model on 127.0.0.1 (never a cloud provider), which
answers a point in 0–1000 normalized window coordinates (calibrated on
qwen3.5). CDI converts it to screen points and refuses anything outside
that window. The image is never stored and the model's answer is a
PROPOSAL: PermissionEngine still authorizes the click.
"""

from __future__ import annotations

import base64
import json
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass

from sam.cdi.mac import Capture

OLLAMA_CHAT = "http://127.0.0.1:11434/api/chat"
_SCHEMA = {
    "type": "object",
    "properties": {
        "found": {"type": "boolean"},
        "x": {"type": "integer"},
        "y": {"type": "integer"},
    },
    "required": ["found", "x", "y"],
}


@dataclass(frozen=True)
class Point:
    x: float
    y: float


Locator = Callable[[Capture, str], "Point | None"]


def to_screen(capture: Capture, nx: int, ny: int) -> Point | None:
    if not (0 <= nx <= 1000 and 0 <= ny <= 1000):
        return None
    window = capture.window
    point = Point(
        window.x + nx / 1000 * window.width, window.y + ny / 1000 * window.height
    )
    return point if window.contains(point.x, point.y) else None


class OllamaLocator:
    def __init__(self, model: Callable[[], str | None], timeout: float = 90.0) -> None:
        self._model = model
        self._timeout = timeout

    def __call__(self, capture: Capture, target: str) -> Point | None:
        model = self._model()
        if not model:
            return None
        body = {
            "model": model,
            "stream": False,
            "think": False,
            "options": {"temperature": 0},
            "format": _SCHEMA,
            "messages": [
                {
                    "role": "user",
                    "content": (
                        "Locate this user-interface element in the screenshot: "
                        f"{target[:120]!r}. Reply as JSON with found (false if it "
                        "is not clearly visible) and the center point x, y."
                    ),
                    "images": [base64.b64encode(capture.png).decode()],
                }
            ],
        }
        request = urllib.request.Request(
            OLLAMA_CHAT,
            data=json.dumps(body).encode(),
            headers={"content-type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=self._timeout) as reply:  # nosec B310
                content = json.loads(reply.read())["message"]["content"]
            answer = json.loads(content)
        except Exception:
            return None
        if not isinstance(answer, dict) or answer.get("found") is not True:
            return None
        x, y = answer.get("x"), answer.get("y")
        if not isinstance(x, int) or not isinstance(y, int):
            return None
        return to_screen(capture, x, y)


__all__ = ["OllamaLocator", "Point", "to_screen"]
