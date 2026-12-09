"""All settings, read from environment variables. See .env.example."""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from typing import Mapping

from .velma import VELMA_STREAM_URL


class ConfigError(ValueError):
    """Raised with every problem found, one per line."""


@dataclass(frozen=True)
class Settings:
    # Velma
    velma_api_key: str
    velma_url: str = VELMA_STREAM_URL
    # Velma's default is 3 concurrent connections per model. Raise it only after
    # Modulate raises the cap on your key.
    velma_max_streams: int = 3
    velma_connect_timeout_s: float = 10.0
    capacity_wait_s: float = 1.0
    # After the caller's audio ends, Velma has this long to send "done".
    done_timeout_s: float = 20.0
    # Audio held while Velma connects or lags. Callers send about 4 KB chunks.
    max_buffered_chunks: int = 2000

    # Redaction policy (server side only, callers cannot change it)
    start_padding_ms: int = 100
    end_padding_ms: int = 0
    speaker_diarization: bool = True

    # Callers
    gateway_token: str = ""

    # Sinks (empty = off)
    out_dir: str = "out"
    webhook_url: str = ""
    webhook_secret: str = ""
    sink_timeout_s: float = 10.0
    llm_base_url: str = ""
    llm_api_key: str = ""
    llm_model: str = ""

    # Service
    host: str = "127.0.0.1"
    port: int = 8080
    db_path: str = "gateway.db"
    max_message_bytes: int = 256 * 1024
    log_level: str = "info"

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> "Settings":
        problems: list[str] = []

        def text(name: str, default: str = "") -> str:
            return env.get(name, default).strip()

        def num(name: str, default, cast, minimum=0):
            raw = text(name)
            if not raw:
                return default
            try:
                value = cast(raw)
            except ValueError:
                problems.append(f"{name}={raw!r} is not a valid {cast.__name__}")
                return default
            if value < minimum:
                problems.append(f"{name} must be at least {minimum}")
            return value

        api_key = text("VELMA_API_KEY")
        if not api_key:
            problems.append("VELMA_API_KEY is not set")

        flag = text("SPEAKER_DIARIZATION", "true").lower()
        if flag not in ("true", "false"):
            problems.append("SPEAKER_DIARIZATION must be true or false")

        out_dir = text("OUT_DIR", "out")
        llm_base_url = text("LLM_BASE_URL")
        llm_model = text("LLM_MODEL")
        if llm_base_url and not llm_model:
            problems.append("LLM_MODEL is not set (needed with LLM_BASE_URL)")
        if llm_base_url and not out_dir:
            problems.append("OUT_DIR is not set (the LLM summary is written there)")
        webhook_url = text("WEBHOOK_URL")
        if webhook_url and not webhook_url.startswith(("https://", "http://")):
            problems.append("WEBHOOK_URL must start with https:// or http://")

        settings = cls(
            velma_api_key=api_key,
            velma_url=text("VELMA_STREAM_URL", VELMA_STREAM_URL),
            velma_max_streams=num("VELMA_MAX_STREAMS", 3, int, 1),
            velma_connect_timeout_s=num("VELMA_CONNECT_TIMEOUT_SECONDS", 10.0, float),
            capacity_wait_s=num("CAPACITY_WAIT_SECONDS", 1.0, float),
            done_timeout_s=num("DONE_TIMEOUT_SECONDS", 20.0, float),
            max_buffered_chunks=num("MAX_BUFFERED_CHUNKS", 2000, int, 1),
            start_padding_ms=num("START_REDACTION_PADDING_MS", 100, int),
            end_padding_ms=num("END_REDACTION_PADDING_MS", 0, int),
            speaker_diarization=flag != "false",
            gateway_token=text("GATEWAY_TOKEN") or secrets.token_urlsafe(18),
            out_dir=out_dir,
            webhook_url=webhook_url,
            webhook_secret=text("WEBHOOK_SECRET"),
            sink_timeout_s=num("SINK_TIMEOUT_SECONDS", 10.0, float),
            llm_base_url=llm_base_url.rstrip("/"),
            llm_api_key=text("LLM_API_KEY"),
            llm_model=llm_model,
            host=text("HOST", "127.0.0.1"),
            port=num("PORT", 8080, int),
            db_path=text("DB_PATH", "gateway.db"),
            log_level=text("LOG_LEVEL", "info").lower(),
        )
        if problems:
            raise ConfigError("\n".join(problems))
        return settings
