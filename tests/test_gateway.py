"""End-to-end: real gateway, real HTTP and WebSocket stack, mock Velma."""

import asyncio
import hashlib
import hmac
import json

import httpx
import pytest
from websockets.asyncio.client import connect
from websockets.exceptions import InvalidStatus

from redaction_gateway.client import stream_file
from redaction_gateway.harness import Stack

from conftest import clip_path

FAST = 40  # playback speed


async def play(stack, clip, **kw):
    return await stream_file(stack.ws_url, stack.token, clip_path(clip), duration_s=clip["duration_sec"], speed=FAST, **kw)


def everything_written(stack) -> str:
    """Every byte the gateway wrote or sent on to a sink, as text."""
    out = [json.dumps(stack.capture.state.webhooks), json.dumps(stack.capture.state.llm)]
    for path in stack.dir.rglob("*"):
        if path.is_file():
            out.append(path.read_bytes().decode("latin-1"))
    return "\n".join(out)


async def test_redacted_output_reaches_every_sink_and_the_value_reaches_none(clip):
    async with Stack("redact") as stack:
        result = await play(stack, clip)
        await asyncio.sleep(0.2)

        assert result.done and result.blocked_reason is None and result.close_code == 1000
        assert len(result.utterances) == 3
        assert "<pii:professional_license_number></pii:professional_license_number>" in result.wire_text
        assert result.audio

        folder = stack.dir / "out" / result.call_id
        lines = [json.loads(line) for line in (folder / "transcript.jsonl").read_text().splitlines()]
        assert [line["utterance"]["text"] for line in lines] == [u["text"] for u in result.utterances]
        assert (folder / "redacted.mp3").read_bytes() == result.audio
        assert (folder / "llm_summary.txt").read_text() == "Summary of 3 line(s)."

        hooks = stack.capture.state.webhooks
        events = [json.loads(h["body"])["event"] for h in hooks]
        assert events == ["utterance"] * 3 + ["call.completed"]
        first = hooks[0]
        expected = hmac.new(b"hook-secret", first["body"].encode(), hashlib.sha256).hexdigest()
        assert first["headers"]["x-gateway-signature"] == f"sha256={expected}"
        assert json.loads(hooks[-1]["body"])["status"] == "completed"

        (llm,) = stack.capture.state.llm
        assert "<pii:professional_license_number>" in llm["messages"][-1]["content"]
        assert clip["value"] not in everything_written(stack) + result.wire_text

        db = (stack.dir / "gateway.db").read_bytes()
        assert b"thanks for picking up" not in db  # the audit log holds counts and timings, never text
        detail = stack.store.call(result.call_id)
        assert detail["status"] == "completed" and detail["utterances"] == 3 and detail["redactions"] == 1


FAILURES = [
    ("error", "velma_unavailable"),
    ("drop", "velma_unavailable"),
    ("credits", "velma_credits"),
    ("auth", "velma_auth"),
    ("capacity", "velma_capacity"),
    ("binary_orphan", "protocol"),
    ("tag_content", "protocol"),
    ("unknown_type", "protocol"),
    ("missing_binary", "protocol"),
]


@pytest.mark.parametrize(("scenario", "reason"), FAILURES)
async def test_any_velma_failure_stops_all_output(clip, scenario, reason):
    async with Stack(scenario) as stack:
        result = await play(stack, clip)
        await asyncio.sleep(0.2)

        assert result.blocked_reason == reason
        assert result.close_code == 4500 and not result.done
        assert len(result.utterances) <= 1  # only what arrived before the failure
        assert result.messages[-1] == {"type": "blocked", "reason": reason}

        # nothing sensitive, and nothing after the trip, anywhere
        assert clip["value"] not in everything_written(stack) + result.wire_text
        assert not stack.capture.state.llm
        events = [json.loads(h["body"]) for h in stack.capture.state.webhooks]
        assert events[-1]["event"] == "call.completed" and events[-1]["status"] == "blocked"
        assert sum(e["event"] == "utterance" for e in events) == len(result.utterances)

        detail = stack.store.call(result.call_id)
        assert detail["status"] == "blocked" and detail["reason"] == reason
        assert any(e["kind"] == "trip" for e in detail["events"])


async def test_stall_after_end_of_audio_blocks(clip):
    async with Stack("stall", done_timeout_s=0.3) as stack:
        result = await play(stack, clip)
        assert result.blocked_reason == "stall" and not result.utterances


async def test_invalid_audio_parameters_never_reach_velma(clip):
    async with Stack("redact") as stack:
        result = await play(stack, clip, audio_params={"audio_format": "mp3", "sample_rate": "16000"})
        assert result.blocked_reason == "bad_params"
        assert result.messages[-1]["detail"]
        assert stack.mock.state.connections == 0


async def test_no_free_stream_slot_blocks_without_calling_velma(clip):
    async with Stack("redact") as stack:
        held = [await stack.pool.acquire() for _ in range(stack.pool.max_streams)]
        result = await play(stack, clip)
        assert result.blocked_reason == "velma_capacity" and not result.utterances
        assert stack.mock.state.connections == 0
        for slot in held:
            slot.release()
        assert (await play(stack, clip)).done  # the slot comes back


async def test_wrong_token_is_refused_before_anything_else(clip):
    async with Stack("redact") as stack:
        with pytest.raises(InvalidStatus):
            await stream_file(stack.ws_url, "wrong", clip_path(clip), speed=FAST)
        assert stack.mock.state.connections == 0 and not stack.store.calls()


async def test_padding_is_server_policy_and_callers_cannot_override_it(clip):
    async with Stack("redact", start_padding_ms=250, end_padding_ms=40) as stack:
        async with connect(f"{stack.ws_url}?token={stack.token}&start_redaction_padding_ms=0&end_redaction_padding_ms=0") as ws:
            await ws.send("")
            async for _ in ws:
                pass
        query = stack.mock.state.queries[0]
        assert query["start_redaction_padding_ms"] == "250" and query["end_redaction_padding_ms"] == "40"
        assert query["api_key"] == "mock-key"


async def test_a_dead_webhook_does_not_stop_the_caller_getting_output(clip):
    async with Stack("redact", webhook_url="http://127.0.0.1:1/hook") as stack:
        result = await play(stack, clip)
        assert result.done and len(result.utterances) == 3
        kinds = [e["kind"] for e in stack.store.call(result.call_id)["events"]]
        assert kinds.count("sink_error") >= 3


async def test_caller_hanging_up_aborts_the_call_and_skips_the_llm(clip):
    async with Stack("redact") as stack:
        async with connect(f"{stack.ws_url}?token={stack.token}") as ws:
            await ws.recv()  # ready
            await ws.send(clip_path(clip).read_bytes()[:4096])
        for _ in range(50):
            calls = stack.store.calls()
            if calls and calls[0]["status"] != "running":
                break
            await asyncio.sleep(0.05)
        assert stack.store.calls()[0]["status"] == "aborted"
        assert not stack.capture.state.llm


async def test_audit_api_needs_the_token_and_holds_no_text(clip):
    async with Stack("redact") as stack:
        result = await stream_file(stack.ws_url, stack.token, clip_path(clip), duration_s=0.5, speed=1.0)
        async with httpx.AsyncClient(base_url=stack.http_url) as http:
            assert (await http.get("/api/calls")).status_code == 401
            assert (await http.get("/api/calls", params={"token": "nope"})).status_code == 401
            auth = {"Authorization": f"Bearer {stack.token}"}
            calls = (await http.get("/api/calls", headers=auth)).json()
            assert calls[0]["id"] == result.call_id
            detail = (await http.get(f"/api/calls/{result.call_id}", headers=auth)).json()
            assert (await http.get("/api/calls/missing", headers=auth)).status_code == 404
            stats = (await http.get("/api/stats", headers=auth)).json()
            health = (await http.get("/healthz")).json()
        assert stats["utterances"] == 3 and {"p50_ms", "p95_ms", "max_ms"} <= stats.keys()
        assert health == {"ok": True, "streams_in_use": 0, "max_streams": 3}
        utterances = [e for e in detail["events"] if e["kind"] == "utterance"]
        assert utterances[1]["tags"] == {"professional_license_number": 1}
        assert all("text" not in e for e in detail["events"])


async def test_lag_is_recorded_only_for_real_time_callers(clip):
    async with Stack("redact") as stack:
        await play(stack, clip)  # sped up: the client says realtime=false
        assert stack.store.lag_stats() == {"utterances": 0}
        await stream_file(stack.ws_url, stack.token, clip_path(clip), speed=1.0)  # no duration: also not real time
        assert stack.store.lag_stats() == {"utterances": 0}
        await stream_file(stack.ws_url, stack.token, clip_path(clip), duration_s=0.5, speed=1.0)
        assert stack.store.lag_stats()["utterances"] == 3
