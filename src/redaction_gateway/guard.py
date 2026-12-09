"""The fail-closed guard. Every redacted event reaches a sink through ``Guard.deliver``.

Once the guard trips, ``deliver`` is a no-op. Nothing else (a late Velma frame,
a retry, a slow task) can push output past that point.
"""

from __future__ import annotations

import logging
from typing import Sequence

from .errors import ClientGone, FailureKind
from .protocol import DoneOut, Event, UtteranceOut, tag_counts
from .sinks import Sink
from .store import Store

log = logging.getLogger("gateway.guard")


class Guard:
    def __init__(self, sinks: Sequence[Sink], store: Store, call_id: str):
        self._sinks = list(sinks)
        self._store = store
        self._call_id = call_id
        self.tripped: FailureKind | None = None
        self.sink_errors = 0

    def trip(self, kind: FailureKind, detail: str) -> bool:
        """Stop all output. Returns False if it had already tripped."""
        if self.tripped is not None:
            return False
        self.tripped = kind
        log.warning("call %s blocked: %s (%s)", self._call_id, kind.value, detail)
        self._store.add_event(self._call_id, "trip", {"reason": kind.value, "detail": detail})
        return True

    async def deliver(self, event: Event, lag_ms: int | None) -> None:
        for sink in self._sinks:
            if self.tripped is not None:
                return
            try:
                await sink.handle(self._call_id, event)
            except ClientGone:
                raise
            except Exception as exc:  # a failing sink must not stop the others
                self._sink_failed(sink.name, exc)
        if self.tripped is not None:
            return
        if isinstance(event, UtteranceOut):
            self._store.add_event(
                self._call_id,
                "utterance",
                {
                    "utterance_uuid": event.uuid,
                    "start_ms": event.start_ms,
                    "duration_ms": event.duration_ms,
                    "speaker": event.speaker,
                    "language": event.language,
                    "chars": len(event.text),
                    "tags": tag_counts(event.text),
                    "audio_window": None
                    if event.clip is None
                    else {"start_ms": event.clip.start_ms, "duration_ms": event.clip.duration_ms},
                    "lag_ms": lag_ms,
                },
            )
        elif isinstance(event, DoneOut):
            self._store.add_event(self._call_id, "done", {"duration_ms": event.duration_ms})

    async def finish(self, status: str, duration_ms: int | None) -> None:
        for sink in self._sinks:
            try:
                await sink.finish(self._call_id, status, duration_ms)
            except Exception as exc:
                self._sink_failed(sink.name, exc)

    def _sink_failed(self, name: str, exc: Exception) -> None:
        self.sink_errors += 1
        log.warning("call %s: sink %s failed: %s", self._call_id, name, type(exc).__name__)
        self._store.add_event(self._call_id, "sink_error", {"sink": name, "error": type(exc).__name__})
