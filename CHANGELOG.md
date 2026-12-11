# Changelog

## Unreleased

- `render.yaml` and a "Deploy to Render" button in the README.

- Docs: new banner and a pipeline infographic. The "When redaction fails" section, the blocked-call demo and its screenshot are gone from the README. Images now live in `docs/images` (sources in `docs/images/src`, rendered by `scripts/render-images.sh`), the live report moved to `docs/results`.

## 0.2.1

- A log filter on uvicorn's loggers masks `token=` and `api_key=` values, and drops `Authorization` header lines and `BINARY` frame lines. This closes the token leak at `info` (`WebSocket /ws?token=...`) and at `debug` (every caller's header), and keeps caller audio out of debug logs. `gateway-leaktest` no longer excludes uvicorn's or websockets' records: it runs the gateway with `main()`'s options at `debug`, scans the same loggers, probes a browser-style connection with `?token=`, and fails if the token appears in any header or URL log line.
- New `MIN_AUDIO_BYTES_PER_SECOND` (default 200) and `RATE_WINDOW_SECONDS` (10): a caller below the floor is blocked as `slow_caller`, so a one-byte-per-0.4 s trickle cannot hold a Velma slot for an hour. Set 0 to turn it off.
- `MAX_BUFFERED_BYTES` must be at least 262144, one whole message. `GATEWAY_TOKEN` must be at least 16 characters.
- Tag categories may be any run of characters without whitespace, `<`, `>` or `/` (Velma documents no list). A category the old pattern refused would have blocked every call that contained it.
- README: receivers must de-duplicate webhook utterances on `(call_id, sequence)`, since retries can deliver one twice. Corrected the claims about the token in logs, `debug` safety, and the live verification row, re-checked against a real gateway at debug.
- `.gitignore` covers `*.db-wal` and `*.db-shm`. In CI the Velma key is visible only to the live leak-test step.

## 0.2.0

**Behaviour changes**

- The gateway contacts Velma only when the first caller audio arrives. `ready` now means "send audio now". A caller that connects and sends nothing never takes a Velma slot.
- New limits, each a named failure: `IDLE_TIMEOUT_SECONDS` (default 30, no audio before or during the call), `MAX_CALL_SECONDS` (3600). A non-empty text frame from the caller is refused (`bad_request`) instead of ignored.
- `MAX_BUFFERED_CHUNKS` is replaced by `MAX_BUFFERED_BYTES` (default 8 MiB). 2000 chunks of 256 KiB was about 512 MB per call.
- Callers authenticate with `Authorization: Bearer <token>`. `?token=` still works for browsers. The access log is off, and a configured token is no longer printed at startup.
- Each sink has its own queue and worker, so a slow caller socket no longer delays the webhook. After a trip, output that was already queued is flushed for up to 2 s, so every sink ends on the same prefix.
- The fixtures moved into the package (`src/redaction_gateway/fixtures`) and `gateway-replay` accepts a clip id (`PLN-01`). Installed copies of `gateway-replay` and `gateway-leaktest` work outside a checkout.
- HTTP status mapping on connect is removed: every failed connection is `velma_unavailable`. Velma's streaming docs list close codes only.

**Fixes**

- Malformed tags no longer pass. Unclosed, mismatched, upper-case, padded and self-closing tags, and any `<pii`, `<phi` or `</p` fragment left after the valid empty markers are removed, now fail the call.
- The Velma key no longer reaches log handlers at `LOG_LEVEL=debug` (connection logs are masked and audio bytes dropped), and a bad `VELMA_STREAM_URL` is rejected at startup. Unexpected errors are logged without a traceback and labelled `internal`, not `protocol`.
- `gateway-leaktest` also searches every output for the Velma key, the gateway token and the LLM and webhook secrets.
- A caller hanging up no longer raises an unhandled exception from `ws.close()`.
- Config validation rejects non-finite and non-positive timeouts, ports outside 1 to 65535, padding over 5000 ms, a non-`ws` Velma URL, an empty `HOST` and an unknown `LOG_LEVEL`, all in the readable list.
- `.env` loading handles inline comments and `export KEY=value`.
- Webhook posts are retried on network errors, 5xx and 429 (`WEBHOOK_RETRIES`). Utterances carry a `sequence` number and `call.completed` carries `utterances`.
- The audit database uses WAL with `synchronous=NORMAL`.
- Docker image runs as a non-root user with a `HEALTHCHECK` and a `.dockerignore`. CI workflow added. Dev dependencies moved to a `dev` dependency group, so `uv sync` installs pytest.
- `.env.example` lists every setting. README: failure diagram, corrected samples and banner, full project layout. 136 tests, up from 60.

## 0.1.0

First release.

- WebSocket gateway (`/ws`) in front of Velma's streaming PII/PHI redaction. Callers send audio, receive redacted utterances and redacted MP3 clips in Velma's own frame order.
- Pairing parser for Velma's JSON and binary frames. An utterance is released only once its audio has arrived.
- Fail-closed guard. Velma errors, close codes, protocol surprises, a tag that carries content, a missing `done` and an audio backlog all stop output for that call.
- Sinks that receive redacted output only: caller echo, files, signed webhook, LLM hand-off.
- Local cap on concurrent Velma streams (default 3).
- SQLite audit log of timings, tag counts, clip windows, failures and output lag. No text, no audio.
- `gateway-leaktest`: plants known values from VoicePII-Bench-EN, searches every output surface and fails on any hit. `--check-audio` re-transcribes the redacted audio with Velma.
- `gateway-replay` and a mock Velma for running everything without keys.
