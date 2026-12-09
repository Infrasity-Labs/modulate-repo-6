import asyncio

import pytest

from redaction_gateway.errors import FailureKind, GatewayError
from redaction_gateway.velma import StreamPool, build_url, scrub, validate_audio_params


def test_container_formats_need_no_parameters():
    assert validate_audio_params({}) == {}
    assert validate_audio_params({"audio_format": "mp3"}) == {"audio_format": "mp3"}


def test_raw_formats_need_rate_and_channels():
    ok = {"audio_format": "mulaw", "sample_rate": "8000", "num_channels": "1"}
    assert validate_audio_params(ok) == ok
    with pytest.raises(ValueError):
        validate_audio_params({"audio_format": "mulaw", "sample_rate": "8000"})


@pytest.mark.parametrize(
    "params",
    [
        {"audio_format": "mp3", "sample_rate": "16000"},  # headers already carry it
        {"sample_rate": "16000", "num_channels": "1"},  # no audio_format
        {"audio_format": "mulaw", "sample_rate": "7000", "num_channels": "1"},
        {"audio_format": "s16le", "sample_rate": "16000", "num_channels": "9"},
        {"audio_format": "opus"},
        {"language": "english"},
    ],
)
def test_invalid_parameters_are_rejected(params):
    with pytest.raises(ValueError):
        validate_audio_params(params)


def test_padding_is_set_by_the_server_url_not_the_caller():
    url = build_url(
        "wss://x/ws", "KEY", {"audio_format": "mp3"}, start_padding_ms=250, end_padding_ms=50, speaker_diarization=False
    )
    assert "start_redaction_padding_ms=250" in url and "end_redaction_padding_ms=50" in url
    assert "speaker_diarization=false" in url and "audio_format=mp3" in url


def test_scrub_removes_the_key_in_both_forms():
    assert "SECRET" not in scrub("failed wss://h/p?api_key=SECRET&x=1 SECRET", "SECRET")
    assert "SECRET" not in scrub("api_key=SECRET", "")


async def test_pool_blocks_when_full_and_frees_on_release():
    pool = StreamPool(1, 0.05)
    slot = await pool.acquire()
    with pytest.raises(GatewayError) as err:
        await pool.acquire()
    assert err.value.kind is FailureKind.VELMA_CAPACITY
    slot.release()
    slot.release()  # releasing twice must not add a slot
    await pool.acquire()
    with pytest.raises(GatewayError):
        await asyncio.wait_for(pool.acquire(), 1)
