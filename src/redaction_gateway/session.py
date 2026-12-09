"""One call: caller audio in, redacted output out, guard in between."""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from dataclasses import dataclass
from typing import Callable, Mapping, Sequence

from starlette.websockets import WebSocket

from .config import Settings
from .errors import ClientGone, FailureKind, GatewayError
from .guard import Guard
from .protocol import DoneOut, ErrorOut, Pairing, ProtocolViolation
from .sinks import ClientSink, Sink
from .store import Store
from .velma import StreamPool, VelmaStream, build_url, scrub, validate_audio_params

log = logging.getLogger("gateway.session")

BLOCKED_CLOSE_CODE = 4500
_END = object()


@dataclass
class Deps:
    settings: Settings
    store: Store
    pool: StreamPool
    make_sinks: Callable[[], Sequence[Sink]]


async def run_call(ws: WebSocket, deps: Deps, params: Mapping[str, str]) -> None:
    """Runs one accepted caller connection to its end. Never raises."""
    s = deps.settings
    call_id = uuid.uuid4().hex[:12]
    started = time.monotonic()
    deps.store.start_call(call_id)
    client = ClientSink(ws)
    guard = Guard([client, *deps.make_sinks()], deps.store, call_id)
    status = "completed"
    slot = None
    try:
        try:
            audio = validate_audio_params(params)
        except ValueError as exc:
            guard.trip(FailureKind.BAD_AUDIO, str(exc))
            await _send_quiet(client, {"type": "blocked", "reason": "bad_params", "detail": str(exc)})
            status = "blocked"
        else:
            slot = await deps.pool.acquire()
            url = build_url(
                s.velma_url,
                s.velma_api_key,
                audio,
                start_padding_ms=s.start_padding_ms,
                end_padding_ms=s.end_padding_ms,
                speaker_diarization=s.speaker_diarization,
            )
            async with VelmaStream(url, s.velma_api_key, s.velma_connect_timeout_s) as velma:
                await client.send_json({"type": "ready", "call_id": call_id})
                await _pump(ws, velma, guard, s, call_id, params)
    except GatewayError as exc:
        guard.trip(exc.kind, scrub(str(exc), s.velma_api_key))
        status = "blocked"
    except ClientGone:
        status = "aborted"
    except Exception as exc:  # anything unexpected fails closed too
        log.exception("call %s: unexpected failure", call_id)
        guard.trip(FailureKind.PROTOCOL, f"unexpected {type(exc).__name__}")
        status = "blocked"
    finally:
        if slot is not None:
            slot.release()

    if guard.tripped is not None:
        status = "blocked"
        if guard.tripped is not FailureKind.BAD_AUDIO:
            await _send_quiet(client, {"type": "blocked", "reason": guard.tripped.value})

    duration_ms = int((time.monotonic() - started) * 1000)
    await guard.finish(status, duration_ms)
    deps.store.end_call(call_id, status, guard.tripped.value if guard.tripped else None, duration_ms)
    try:
        if status == "completed":
            await ws.close(code=1000)
        else:
            await ws.close(code=BLOCKED_CLOSE_CODE if status == "blocked" else 1001)
    except RuntimeError:
        pass


async def _send_quiet(client: ClientSink, payload: dict) -> None:
    try:
        await client.send_json(payload)
    except ClientGone:
        pass


async def _pump(
    ws: WebSocket, velma: VelmaStream, guard: Guard, s: Settings, call_id: str, params: Mapping[str, str]
) -> None:
    queue: asyncio.Queue = asyncio.Queue(maxsize=s.max_buffered_chunks)
    end_sent = asyncio.Event()
    first_audio_at: list[float] = []

    def enqueue(item: object) -> None:
        try:
            queue.put_nowait(item)
        except asyncio.QueueFull:
            raise GatewayError(FailureKind.BACKLOG, "audio is arriving faster than Velma takes it") from None

    async def read_client() -> None:
        while True:
            message = await ws.receive()
            if message["type"] == "websocket.disconnect":
                raise ClientGone()
            if message.get("bytes") is not None:
                if not first_audio_at:
                    first_audio_at.append(time.monotonic())
                enqueue(message["bytes"])
            elif message.get("text") == "":
                enqueue(_END)
                return

    async def write_velma() -> None:
        while True:
            item = await queue.get()
            if item is _END:
                await velma.end_audio()
                end_sent.set()
                return
            await velma.send_audio(item)

    # Lag only means something when audio arrives in real time. Callers that replay faster say realtime=false.
    realtime = params.get("realtime", "true").lower() != "false"

    async def read_velma() -> None:
        pairing = Pairing()
        async for frame in velma.frames():
            try:
                events = pairing.text(frame) if isinstance(frame, str) else pairing.binary(frame)
            except ProtocolViolation as exc:
                raise GatewayError(FailureKind.PROTOCOL, str(exc)) from None
            for event in events:
                if isinstance(event, ErrorOut):
                    raise await velma.closed_error(had_error_message=True)
                lag_ms = None
                if realtime and first_audio_at and hasattr(event, "end_ms"):
                    lag_ms = int((time.monotonic() - first_audio_at[0]) * 1000) - event.end_ms
                await guard.deliver(event, lag_ms)
                if isinstance(event, DoneOut):
                    return
        raise await velma.closed_error()

    async def watchdog() -> None:
        await end_sent.wait()
        await asyncio.sleep(s.done_timeout_s)
        raise GatewayError(FailureKind.STALL, f"no done message {s.done_timeout_s:g}s after the audio ended")

    main = asyncio.create_task(read_velma(), name=f"{call_id}-read-velma")
    helpers = [
        asyncio.create_task(read_client(), name=f"{call_id}-read-client"),
        asyncio.create_task(write_velma(), name=f"{call_id}-write-velma"),
        asyncio.create_task(watchdog(), name=f"{call_id}-watchdog"),
    ]
    tasks = {main, *helpers}
    try:
        while not main.done():
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                if task is not main:
                    task.result()  # re-raises a helper failure
        main.result()
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
