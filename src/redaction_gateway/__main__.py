"""Run the gateway: ``redaction-gateway`` or ``python -m redaction_gateway``."""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

import uvicorn

from .app import create_app
from .config import ConfigError, Settings


def load_dotenv(path: Path) -> None:
    """Minimal .env reader. Real environment variables win."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, _, value = line.partition("=")
        os.environ.setdefault(name.strip(), value.strip().strip("'\""))


def main() -> None:
    load_dotenv(Path(".env"))
    try:
        settings = Settings.from_env(os.environ)
    except ConfigError as exc:
        print("Configuration problems:", file=sys.stderr)
        for line in str(exc).splitlines():
            print(f"  - {line}", file=sys.stderr)
        print("Copy .env.example to .env and fill it in.", file=sys.stderr)
        raise SystemExit(2)

    logging.basicConfig(level=settings.log_level.upper(), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    outputs = [name for name, on in (
        ("files in " + settings.out_dir, settings.out_dir),
        ("webhook", settings.webhook_url),
        ("LLM hand-off", settings.llm_base_url),
    ) if on]  # fmt: skip
    print(f"Callers connect to : ws://{settings.host}:{settings.port}/ws?token=<GATEWAY_TOKEN>")
    print(f"Gateway token      : {settings.gateway_token}")
    print(f"Outputs            : caller echo{''.join(', ' + o for o in outputs)}")
    print("Fail closed        : any Velma error, protocol surprise or stall stops all output for that call")
    uvicorn.run(
        create_app(settings),
        host=settings.host,
        port=settings.port,
        log_level=settings.log_level,
        ws_max_size=settings.max_message_bytes,
        proxy_headers=True,
    )


if __name__ == "__main__":
    main()
