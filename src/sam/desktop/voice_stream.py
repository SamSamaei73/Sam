"""Streaming speech for owner voice turns: model text → phrases → tickets.

While the model is still writing, each complete phrase is cleaned for speech
(``spoken_text``) and queued through ``SamSpeechService.queue`` — the SAME
validation, privacy and permission path as any reply — and its single-use
ticket is appended to the turn's stream. The webview polls the stream with
an id it generated for this turn and plays tickets in order, so Sam starts
speaking after the first sentence instead of after the whole answer.

Streams exist only for owner turns, are bounded (phrases, lifetime, count)
and carry ticket ids only: never text, never a provider or a voice choice.
"""

from __future__ import annotations

import re
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from threading import RLock
from typing import TYPE_CHECKING

from sam.voice.speaking_style import PhraseBuffer, split_by_language, spoken_text

if TYPE_CHECKING:
    from sam.desktop.runtime import DesktopRuntime

STREAM_ID = re.compile(r"^[0-9a-f]{32}$")
MAX_STREAMS = 8
MAX_PHRASES = 60
STREAM_TTL = 300.0


@dataclass
class _Stream:
    created: float = field(default_factory=time.monotonic)
    tickets: list[str] = field(default_factory=list)
    done: bool = False
    failed: bool = False
    spoke: bool = False


class VoiceStreams:
    def __init__(self, runtime: DesktopRuntime) -> None:
        self._runtime = runtime
        self._lock = RLock()
        self._streams: OrderedDict[str, _Stream] = OrderedDict()

    def begin(self, stream_id: str | None) -> str | None:
        if stream_id is None or not STREAM_ID.fullmatch(stream_id):
            return None
        with self._lock:
            now = time.monotonic()
            for key in [
                k for k, v in self._streams.items() if now - v.created > STREAM_TTL
            ]:
                del self._streams[key]
            if stream_id in self._streams:
                return None  # never reuse an id
            self._streams[stream_id] = _Stream()
            while len(self._streams) > MAX_STREAMS:
                self._streams.popitem(last=False)
        return stream_id

    def writer(self, stream_id: str, language: str) -> StreamWriter:
        return StreamWriter(self, stream_id, language)

    def _append(self, stream_id: str, phrase: str, language: str) -> None:
        text = spoken_text(phrase)
        if not text:
            return
        with self._lock:
            stream = self._streams.get(stream_id)
            if stream is None or stream.done or len(stream.tickets) >= MAX_PHRASES:
                return
        # Each language run gets the owner's voice for THAT language; runs
        # break only at sentence boundaries (never mid-sentence).
        for run_language, run in split_by_language(text, language):
            ticket = self._runtime.sam_speech.queue(run, run_language)
            with self._lock:
                stream = self._streams.get(stream_id)
                if stream is None:
                    return
                if ticket.status == "ok" and ticket.speech_id:
                    stream.tickets.append(ticket.speech_id)
                    stream.spoke = True
                else:
                    stream.failed = True

    def finish(self, stream_id: str) -> None:
        with self._lock:
            stream = self._streams.get(stream_id)
            if stream is not None:
                stream.done = True

    def spoke(self, stream_id: str) -> bool:
        with self._lock:
            stream = self._streams.get(stream_id)
            return bool(stream and stream.spoke)

    def poll(self, stream_id: str, after: int) -> tuple[list[str], bool, bool]:
        with self._lock:
            stream = self._streams.get(stream_id)
            if stream is None:
                return [], True, False
            return list(stream.tickets[max(0, after) :]), stream.done, True


class StreamWriter:
    """The trusted text sink for one turn (see ``sam.models.streaming``)."""

    def __init__(self, streams: VoiceStreams, stream_id: str, language: str) -> None:
        self._streams = streams
        self._id = stream_id
        self._language = language
        self._buffer = PhraseBuffer()
        self.received = 0

    def __call__(self, delta: str) -> None:
        self.received += len(delta)
        for phrase in self._buffer.feed(delta):
            self._streams._append(self._id, phrase, self._language)

    def complete(self, final_text: str | None) -> None:
        """End of the model output. If nothing streamed (a provider that
        cannot stream), speak the final reply phrase by phrase instead."""

        if self.received == 0 and final_text:
            for phrase in self._buffer.feed(final_text):
                self._streams._append(self._id, phrase, self._language)
        rest = self._buffer.flush()
        if rest:
            self._streams._append(self._id, rest, self._language)
        self._streams.finish(self._id)

    def abort(self) -> None:
        self._buffer.flush()
        self._streams.finish(self._id)


__all__ = ["STREAM_ID", "StreamWriter", "VoiceStreams"]
