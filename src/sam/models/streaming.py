"""A trusted, per-request sink for streamed model text.

Only trusted Sam code (the voice turn pipeline) sets a sink, for the duration
of one request. A provider that can stream forwards ONLY assistant text deltas,
and only after the run has proven its isolation (subscription auth, no tools).
Streamed text is display/speech material, never authority: the final reply is
still validated by the router, and each spoken phrase still passes the speech
service's own validation and privacy checks before playback.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar

TextSink = Callable[[str], None]

_SINK: ContextVar[TextSink | None] = ContextVar("sam_text_stream", default=None)


@contextmanager
def stream_text_to(sink: TextSink) -> Iterator[None]:
    token = _SINK.set(sink)
    try:
        yield
    finally:
        _SINK.reset(token)


def current_sink() -> TextSink | None:
    return _SINK.get()


__all__ = ["TextSink", "current_sink", "stream_text_to"]
