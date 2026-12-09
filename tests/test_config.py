import pytest

from redaction_gateway.config import ConfigError, Settings


def test_defaults_and_generated_token():
    s = Settings.from_env({"VELMA_API_KEY": "k"})
    assert s.velma_max_streams == 3 and s.start_padding_ms == 100 and s.end_padding_ms == 0
    assert s.speaker_diarization and len(s.gateway_token) >= 16


def test_every_problem_is_reported_at_once():
    with pytest.raises(ConfigError) as err:
        Settings.from_env(
            {"VELMA_MAX_STREAMS": "0", "LLM_BASE_URL": "http://llm", "WEBHOOK_URL": "ftp://x", "SPEAKER_DIARIZATION": "maybe"}
        )
    text = str(err.value)
    for needle in ("VELMA_API_KEY", "VELMA_MAX_STREAMS", "LLM_MODEL", "WEBHOOK_URL", "SPEAKER_DIARIZATION"):
        assert needle in text


def test_llm_needs_somewhere_to_write():
    with pytest.raises(ConfigError, match="OUT_DIR"):
        Settings.from_env({"VELMA_API_KEY": "k", "LLM_BASE_URL": "http://l", "LLM_MODEL": "m", "OUT_DIR": ""})
