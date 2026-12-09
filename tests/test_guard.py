from redaction_gateway.errors import FailureKind
from redaction_gateway.guard import Guard
from redaction_gateway.protocol import UtteranceOut
from redaction_gateway.store import Store


class Recorder:
    def __init__(self, name, on_handle=None):
        self.name = name
        self.seen = []
        self._on_handle = on_handle

    async def handle(self, call_id, event):
        self.seen.append(event)
        if self._on_handle:
            self._on_handle()

    async def finish(self, call_id, status, duration_ms):
        self.finished = status


def event(text="hi"):
    return UtteranceOut("u", text, 0, 1, 1, "en", None, None)


async def test_nothing_is_delivered_after_the_guard_trips(tmp_path):
    store = Store(str(tmp_path / "a.db"))
    store.start_call("c")
    sink = Recorder("a")
    guard = Guard([sink], store, "c")
    await guard.deliver(event("one"), None)
    assert guard.trip(FailureKind.VELMA_ERROR, "boom")
    assert not guard.trip(FailureKind.STALL, "later")  # first reason wins
    await guard.deliver(event("two"), None)
    assert [e.text for e in sink.seen] == ["one"]
    assert guard.tripped is FailureKind.VELMA_ERROR


async def test_a_trip_during_delivery_stops_the_remaining_sinks(tmp_path):
    store = Store(str(tmp_path / "a.db"))
    store.start_call("c")
    guard = Guard([], store, "c")
    first = Recorder("first", on_handle=lambda: guard.trip(FailureKind.PROTOCOL, "x"))
    second = Recorder("second")
    guard._sinks = [first, second]
    await guard.deliver(event(), None)
    assert first.seen and not second.seen


async def test_a_failing_sink_is_recorded_and_does_not_stop_the_others(tmp_path):
    store = Store(str(tmp_path / "a.db"))
    store.start_call("c")

    class Broken(Recorder):
        async def handle(self, call_id, event):
            raise OSError("disk full")

    good = Recorder("good")
    guard = Guard([Broken("broken"), good], store, "c")
    await guard.deliver(event(), None)
    assert good.seen and guard.sink_errors == 1
    kinds = [e["kind"] for e in store.call("c")["events"]]
    assert "sink_error" in kinds and "utterance" in kinds
