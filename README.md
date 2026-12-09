<p align="center">
  <img src="docs/banner.png" alt="Voice redaction gateway: only redacted audio and text leave the call" width="100%">
</p>

<p align="center">
  <img alt="Python 3.11+" src="https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white">
  <img alt="WebSocket" src="https://img.shields.io/badge/WebSocket-gateway-1b1917">
  <img alt="Modulate Velma" src="https://img.shields.io/badge/Modulate-Velma-E5483D">
  <img alt="175 tests" src="https://img.shields.io/badge/tests-175%20passing-1C9A68">
  <img alt="MIT licence" src="https://img.shields.io/badge/licence-MIT-lightgrey">
</p>

# Voice redaction gateway

A small Python service that sits between a live call (or a voice agent) and everything downstream, and lets **only redacted audio and text through**.

Audio goes to [Modulate Velma](https://docs.modulate.ai/get-started/pii) streaming PII/PHI redaction. The gateway hands the redacted transcript and the redacted audio, with the sensitive ranges silenced, to your sinks: the caller, files, a webhook, an LLM. If Velma errors, closes the stream, stalls or sends something the gateway cannot trust, **the gateway stops all output for that call**. [Live results](#verification-status) from a run against the real API are below.

> **Demo only.** Redaction is a model's estimate. It can miss a value or silence more than the value. Run [the leak test](#the-leak-test) on your own audio before you rely on it.

<p align="center">
  <a href="#try-it-in-two-minutes-no-keys">Try it</a> ·
  <a href="#run-it-for-real">Real calls</a> ·
  <a href="#how-it-works">How it works</a> ·
  <a href="#when-redaction-fails">Failures</a> ·
  <a href="#the-leak-test">Leak test</a> ·
  <a href="#configuration">Configuration</a> ·
  <a href="#verification-status">Status</a>
</p>

## Try it in two minutes, no keys

Needs Python 3.11+ and [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/Infrasity-Labs/modulate-repo-6.git
cd modulate-repo-6
uv sync                    # installs the package and the dev group (pytest)

uv run gateway-replay PLN-01
```

`PLN-01` is one of ten bundled clips. The replay starts the real gateway and a **mock Velma**, then streams the clip through the WebSocket as a caller would. Any audio file path works too.

```text
Mock Velma, scenario 'redact'. It returns scripted redactions and silent audio, it does not analyse the audio.
Replaying PLN-01.mp3 (9.7s) at x4

  [  0.0s] speaker 1 (en): Hi, thanks for picking up.
  [  1.8s] speaker 1 (en): My license number is <pii:professional_license_number></pii:professional_license_number>, could you confirm that's correct?
  [  6.4s] speaker 1 (en): Let me know if you need anything else from me.

Result: 3 utterances, 1 redactions {'professional_license_number': 1}, 88173 bytes of redacted audio
Wrote redacted.mp3
```

<p align="center">
  <img src="docs/screenshots/shot-replay.png" alt="gateway-replay: a clean call, with a redaction tag in the second utterance" width="92%">
</p>

Watch it fail closed: `uv run gateway-replay PLN-01 --scenario drop`

```text
  [  0.0s] speaker 1 (en): Hi, thanks for picking up.
call b65163c9022c blocked: velma_unavailable (Velma closed the stream with code 1011)
  BLOCKED (velma_unavailable): the gateway stopped all output for this call

Result: 1 utterances, 0 redactions , 16362 bytes of redacted audio
Call did not finish: redacted.mp3 not written (the 16362 bytes received are partial)
```

<p align="center">
  <img src="docs/screenshots/shot-blocked.png" alt="gateway-replay: Velma drops the stream, the gateway blocks the call" width="92%">
</p>

Other mock scenarios: `error`, `credits`, `auth`, `capacity`, `stall`, `binary_orphan`, `missing_binary`, `tag_content`, `unknown_type`, and `leak` (a value left in the text, on purpose). The mock follows Velma's documented frames and close codes and never analyses audio. It finds a bundled clip by hashing its first bytes. `FIXTURES_DIR` points it at your own clips and manifest.

An installed copy works anywhere, not only in a checkout: `pip install .` then `gateway-replay PLN-01`. The clips ship inside the package.

## Run it for real

You need a Velma API key from [platform.modulate.ai](https://platform.modulate.ai/signup-request).

```bash
cp .env.example .env     # set VELMA_API_KEY, optionally GATEWAY_TOKEN, WEBHOOK_URL, LLM_BASE_URL
uv run redaction-gateway
uv run gateway-replay PLN-01 --url ws://127.0.0.1:8080/ws --token <GATEWAY_TOKEN>
```

Point your voice stack at the gateway, and let the next system read the gateway's output. Add `--velma live` to `gateway-replay` to run a clip against the real API in-process (spends credits).

Docker: `docker build -t redaction-gateway . && docker run --env-file .env -p 8080:8080 -v gateway:/data redaction-gateway`. The image runs as a non-root user and has a `HEALTHCHECK` on `/healthz`.

## How it works

```mermaid
flowchart LR
    A["Caller or voice agent"] -->|"WebSocket /ws<br/>Bearer token + audio"| B["Inbox<br/>byte-bounded queue"]
    B -->|"first audio:<br/>take a slot"| P["Stream pool<br/>3 = Velma's default cap"]
    P --> C["Velma streaming<br/>PII/PHI redaction"]
    B -->|"same bytes"| C
    C -->|"utterance JSON + MP3 clip,<br/>done"| D["Pairing<br/>parser"]
    D --> E{"Guard"}
    E --> F["queue: caller echo"]
    E --> G["queue: files"]
    E --> H["queue: webhook<br/>retries, sequence numbers"]
    E --> I["queue: LLM sink<br/>collects text, calls the<br/>model at call end"]
    E -.->|"counts and timings"| J[("Audit log<br/>SQLite")]
    W["Watchdog<br/>idle, data rate, max duration,<br/>done timeout"] -.-> E
```

1. **Connect.** The caller opens `/ws` with its token and gets `ready`. Audio parameters are checked against Velma's rules first.
2. **Wait for audio.** The gateway reads the caller's socket straight away but contacts Velma only when the first audio arrives. A caller that connects and says nothing never takes a Velma slot, and is dropped after `IDLE_TIMEOUT_SECONDS`.
3. **Stream.** Audio is forwarded to Velma unchanged. It goes nowhere else: no sink, log or database row ever receives it.
4. **Pair.** Velma sends an `utterance` JSON frame, followed by a binary MP3 frame **only when** `redacted_audio` is not null. The parser holds the utterance until its audio arrives.
5. **Check and release.** Types, timings and tags are validated, and every message is rebuilt from checked fields. A tag that is not exactly an empty marker is a failure. The guard then queues the event for every sink. Each sink has its own queue and worker, so a slow caller socket does not delay the webhook.
6. **Finish.** After `done`, queued output is flushed and sinks are told how the call ended. The LLM hand-off runs only for completed calls.

**Tags.** A valid marker is exactly `<pii:category></pii:category>` or `<phi></phi>`, where the category is any run of characters that cannot break out of the tag (no whitespace, `<`, `>` or `/`). Velma's docs give no list of categories, and live it has returned `professional_license`, `account_balance`, `firstname`, `lastname` and `beneficiary`, so the pattern is deliberately loose: a category it refused would block every call that contains it. The gateway strips those, and if any `<pii`, `<phi` or `</p` fragment is left, the call fails. Unclosed (`<pii:ssn>123-45-6789`), mismatched, upper-case, padded (`<phi >`) and self-closing (`<pii:ssn/>`) tags all fail, because a value may be sitting next to them.

**Caller protocol.** Send the token as `Authorization: Bearer <token>`, then binary audio frames, then an empty text frame (`""`). Any other text frame is refused (`bad_request`). Raw audio (`mulaw`, `s16le`...) needs `audio_format`, `sample_rate` and `num_channels` in the URL, containers (`mp3`, `wav`...) must not send the last two, same as [Velma](https://docs.modulate.ai/api-reference/redaction/streaming). Optional: `language`, and `realtime=false` when streaming faster than real time. Redaction padding is a server setting callers cannot change.

| Gateway sends | Meaning |
| - | - |
| `{"type":"ready","call_id":"..."}` | The call is accepted. Send audio now. Velma is contacted once it arrives |
| `{"type":"utterance",...,"redacted_audio":{...}\|null}` | Redacted text. A binary MP3 frame follows only when `redacted_audio` is not null |
| `{"type":"done",...,"trailing_redacted_audio":{...}\|null}` | End of call. A binary MP3 frame follows only when it is not null |
| `{"type":"blocked","reason":"..."}` | The guard tripped. Nothing follows. The socket closes with `4500` |

This is Velma's own frame shape, so a client written for Velma works against the gateway. Concatenate the binary frames in order to get the redacted MP3.

## When redaction fails

There is one policy: **stop**. Each failure has a name so you can alert on it. It appears in the `blocked` message, the audit log and the webhook.

| Reason | Triggered by |
| - | - |
| `velma_unavailable` | Any failed connection (refused, timed out, bad handshake), close `1011`, the stream drops |
| `velma_auth` | Close `4001`, `4003` or `4004` |
| `velma_credits` | Close `4029` (out of credits) or `4031` (monthly limit) |
| `velma_capacity` | Close `4030`, or no free local stream slot within `CAPACITY_WAIT_SECONDS` |
| `velma_error` | An `error` message followed by a close code not listed here |
| `bad_audio` | Close `1003` |
| `bad_params` | The caller's audio parameters break Velma's rules. Velma is never contacted |
| `bad_request` | The caller sent a text frame other than the empty end marker |
| `protocol` | A binary frame nobody announced, audio announced and not sent, an unknown message type, a malformed field, a malformed or loaded tag, anything after `done` |
| `stall` | No `done` within `DONE_TIMEOUT_SECONDS` of the caller ending the audio |
| `idle` | No caller audio for `IDLE_TIMEOUT_SECONDS`, before or during the call |
| `slow_caller` | Audio arrived below `MIN_AUDIO_BYTES_PER_SECOND` over a `RATE_WINDOW_SECONDS` window. A caller trickling one byte every 0.4 s would otherwise hold a Velma slot until `MAX_CALL_SECONDS` |
| `max_duration` | The call ran past `MAX_CALL_SECONDS` |
| `backlog` | Caller audio queued past `MAX_BUFFERED_BYTES` while Velma was slow, or the caller stopped reading its output |
| `internal` | A bug in the gateway. Logged without a traceback, which could carry the Velma URL |

```mermaid
flowchart TD
    F1["Velma error, close code<br/>or dropped stream"] --> T
    F2["Protocol surprise:<br/>orphan audio, bad tag"] --> T
    F3["Stall: no done<br/>after the audio ends"] --> T
    F4["Idle caller, max duration,<br/>backlog, bad frame"] --> T
    T{"Guard trips<br/>first reason wins"} --> A["Accept nothing new"]
    A --> B["Flush what was already<br/>validated and queued, up to 2 s"]
    B --> C["Stop the sink workers,<br/>free the Velma slot"]
    C --> D["Caller gets blocked + reason,<br/>socket closes with 4500"]
    C --> E["Webhook gets call.completed<br/>status blocked, no content"]
    C --> F["LLM hand-off skipped"]
    C --> G["Audit log keeps the trip reason"]
```

- The guard is the only path to a sink. Once it trips, a late frame or a retry cannot push output past it.
- Output queued before the trip was already validated, so it is flushed (for up to 2 s) and every sink ends on the same prefix of the call. Nothing queued after the trip.
- A failing sink (a dead webhook, a full disk) is logged as `sink_error` and does not stop the others. It never receives anything unredacted.
- Webhook posts are retried on network errors, 5xx and 429 (`WEBHOOK_RETRIES`, default 2). Each utterance carries a `sequence` number and `call.completed` carries `utterances`, so a receiver can tell when one is missing. **Receivers must de-duplicate on `(call_id, sequence)`:** a retry after a timeout can deliver the same utterance twice.

## The leak test

`gateway-leaktest` is the check that fails the build. It streams the ten bundled clips (a slice of [VoicePII-Bench-EN](https://github.com/modulate-ai/VoicePII-Bench-EN), one planted value per clip) through a real gateway and searches everything the value could end up in: what the caller received, files, webhook bodies, LLM requests, the audit database, the logs, and with `--check-audio` the redacted audio re-transcribed by Velma.

A value is leaked if it appears whole (ignoring case, spacing and punctuation), if its digits appear in a run of four or more, or if a name or identifier only the value uses appears. A clip with **no redaction tag at all** also fails, so a gateway that removed nothing cannot pass silently.

It also searches every surface for the **credentials**: the Velma key, the gateway token, and the LLM and webhook secrets. One of those in the logs fails the run, even when every planted value stayed out.

```bash
uv run gateway-leaktest                                    # mock Velma, exit 0 or 1
uv run gateway-leaktest --scenario leak --clips PLN-01     # proves it fails when a value comes out
VELMA_API_KEY=... uv run gateway-leaktest --velma live --speed 1 --check-audio --report results/live-leaktest.json
```

<p align="center">
  <img src="docs/screenshots/shot-leaktest.png" alt="gateway-leaktest against live Velma: 10 clips, 0 leaks" width="92%">
</p>

[`.github/workflows/ci.yml`](.github/workflows/ci.yml) runs the tests and the mock leak test on every push and pull request, and the live one on pushes when a `VELMA_API_KEY` secret is set. The key is visible to that one step only.

## Configuration

Everything is an environment variable. [`.env.example`](.env.example) lists every one. The main ones:

| Variable | Default | Purpose |
| - | - | - |
| `VELMA_API_KEY` | required | Velma key |
| `GATEWAY_TOKEN` | random | Callers and the audit API need it. At least 16 characters. A random one is printed at startup if unset. A configured one is never printed |
| `VELMA_MAX_STREAMS` | `3` | Local cap on concurrent Velma streams. Velma's default is 3 per model |
| `START_REDACTION_PADDING_MS` / `END_REDACTION_PADDING_MS` | `100` / `0` | Extra silence around each redacted range. Raise the end padding if trailing syllables survive |
| `OUT_DIR` | `out` | Transcripts, redacted MP3 and LLM summaries per call. Empty turns the file sink off |
| `WEBHOOK_URL`, `WEBHOOK_SECRET` | empty | One JSON POST per utterance and call end, no audio. HMAC-SHA256 in `X-Gateway-Signature` |
| `LLM_BASE_URL`, `LLM_MODEL`, `LLM_API_KEY` | empty | Hand the redacted transcript of a finished call to an OpenAI-compatible `/chat/completions` |
| `IDLE_TIMEOUT_SECONDS` / `MAX_CALL_SECONDS` | `30` / `3600` | Silent callers and over-long calls are blocked and free their slot |
| `MIN_AUDIO_BYTES_PER_SECOND` / `RATE_WINDOW_SECONDS` | `200` / `10` | Slow callers are blocked. 0 turns the check off |
| `MAX_BUFFERED_BYTES` | `8388608` | Audio held while Velma connects or lags. Bytes, not chunks, because callers choose the chunk size. At least 262144 (one whole message) |
| `DONE_TIMEOUT_SECONDS` | `20` | How long Velma has to send `done` after the audio ends |
| `DB_PATH`, `LOG_LEVEL` | `gateway.db`, `info` | Audit log, log level. At `debug` the token, the Velma key and caller audio stay out of the logs (see Security). Websocket frames are still logged as truncated heads and tails, which hold no transcript text |

Bad values stop startup with one readable list: non-finite or non-positive timeouts, a port outside 1 to 65535, padding over 5000 ms, a `VELMA_STREAM_URL` that is not `ws://` or `wss://`, an unknown `LOG_LEVEL`, a `GATEWAY_TOKEN` under 16 characters, a `MAX_BUFFERED_BYTES` under one message. `.env` supports `export KEY=value` lines and `# comments` after a value.

**Audit log.** SQLite in WAL mode. Per utterance: id, timings, speaker, language, character count, tag counts by category, audio window and lag. Never text, never audio. Read it with `GET /api/calls`, `/api/calls/{id}` and `/api/stats` (token required) and `GET /healthz`. Velma's streaming endpoint returns no `redaction_ranges` (only batch does), so the log holds tag counts and clip windows instead. Lag is recorded only for callers that stream in real time.

**Security.**
- **Token.** Send `Authorization: Bearer <token>`, compared in constant time, and use at least 16 characters. Browsers cannot set headers on a WebSocket, so `?token=` also works, but a token in a URL lands in proxy logs and browser history. The gateway's access log is off, and a filter on uvicorn's loggers masks `token=` and `api_key=` values and drops `Authorization` header lines and `BINARY` frame lines (caller audio), so at `info` the line is `WebSocket /ws?token=***` and at `debug` no header or audio line appears. The leak test runs the server with `main()`'s options at `debug` and fails if the token shows up in any log line, header or URL.
- **Velma key.** Lives in `.env` or the environment. Velma's WebSocket URLs carry it in the query string, so connection logs go through a logger that masks `api_key=` and drops audio bytes (checked at `debug` in the tests and by the live leak test). Errors are scrubbed, and a bad `VELMA_STREAM_URL` is rejected at startup before it can appear in an exception.
- **Webhooks.** Verify `X-Gateway-Signature` against the raw body.
- Rotate any key pasted into a chat, ticket or commit.

## Project layout

| File | Role |
| - | - |
| `src/redaction_gateway/protocol.py` | Pairing of Velma's JSON and binary frames, tag checks. Pure code, no I/O |
| `src/redaction_gateway/guard.py` | The fail-closed guard and the per-sink queues. The only path to a sink |
| `src/redaction_gateway/session.py` | One call: inbox, Velma stream, watchdog |
| `src/redaction_gateway/velma.py` | Velma client, parameter rules, close-code mapping, stream pool, key-masking logger |
| `src/redaction_gateway/sinks.py` | Caller echo, files, webhook, LLM hand-off |
| `src/redaction_gateway/errors.py` | Failure kinds |
| `src/redaction_gateway/config.py`, `__main__.py` | Settings and their validation, `redaction-gateway` entry point and `.env` loader |
| `src/redaction_gateway/app.py`, `store.py` | `/ws` and `/api/*`, SQLite audit log |
| `src/redaction_gateway/leak.py`, `leaktest.py` | Leak detection and the CLI that fails the build |
| `src/redaction_gateway/mock_velma.py`, `harness.py`, `client.py`, `replay.py` | Mock Velma, in-process stack for tests and CLIs, test caller, replay CLI |
| `src/redaction_gateway/fixtures/` | Ten VoicePII-Bench-EN clips, see [SOURCES.md](src/redaction_gateway/fixtures/SOURCES.md) |
| `docs/images/src/*.html` | Sources of the banner and the screenshots |

## Tests

```bash
uv run pytest -q
```

175 tests in about 40 seconds, no network: frame pairing, malformed tags and category names, parameter and config rules, the stream pool, the guard (nothing accepted after a trip, slow sinks isolated, queued output flushed), sinks and webhook retries, the audit store, `.env` loading, the uvicorn log filter against a real debug-level server, key-not-in-logs, and end-to-end calls through the real HTTP and WebSocket stack against the mock Velma: nine Velma failure scenarios that must stop all output, idle and slow callers that must not hold the pool, call limits, refused frames, tokens, hang-ups with no traceback, and the leak test passing on clean output and failing on a planted value or a credential in the logs.

## Verification status

| Verified | How |
| - | - |
| Pairing, tags, parameter rules, guard, config, leak detection, store, `.env` | Unit tests |
| Ingest, every sink, every failure path, limits, audit log | End-to-end tests against a **mock** Velma that follows the documented frames and close codes |
| **Live Velma streaming redaction** (MP3 input) | `gateway-leaktest --velma live --speed 1 --check-audio`, all 10 clips, 2026-12-09, New Delhi, India, after the log filter landed: 0 of 10 planted values came out anywhere, including the re-transcribed redacted audio, the Velma key and gateway token appeared in no output or log line (the uvicorn and websocket loggers included, at `debug`, plus a browser-style connection with the token in the URL), and all 10 clips had a redaction tag |
| **Live latency** | Lag after the end of speech over 19 utterances: p50 1969 ms, p95 2669 ms, max 2963 ms. It includes Velma ending the utterance at a pause and, since the gateway now connects to Velma only when audio arrives, the connection set-up on every call (before that change: p50 1062 ms, p95 1629 ms). Run-to-run spread is about 10 percent. Report: [results/live-leaktest.json](results/live-leaktest.json) |
| **A bad key** | Velma closes with `4001`, mapped to `velma_auth`, the caller is told `blocked`, nothing is released |
| **A non-editable install** | `pip install .` in a fresh venv, then `gateway-replay PLN-01` and `gateway-leaktest` run outside the checkout |

| Not yet verified | Why |
| - | - |
| Accuracy beyond ten clips | One value per clip proves the pipeline, not detection quality. Run your own audio |
| Phone and noisy audio | The fixtures are clean synthetic speech |
| Live credits, capacity, `1011` and stall failures | Exercised against the mock only |
| Concurrency above 3 | Needs a key with a raised cap |
| The Docker image and the CI workflow | Written and reviewed, not run: no Docker daemon or GitHub Actions run was available |

Velma named categories differently from the mock (`<pii:professional_license>`) and split `my spouse Anna Kowalski` into `firstname`, `lastname` and `beneficiary` tags, leaving the word "spouse" in the text.

## Limits

- **Redaction is probabilistic.** All entity types Velma detects are redacted. Per-entity choice is not available.
- **Padded ranges.** Silenced audio can be wider than the words (defaults: 100 ms before, 0 after).
- **Up to 100 ms shorter.** When under 100 ms of audio trails the last utterance, Velma does not return it.
- **Partial output after a trip.** Utterances released before a failure stay released. For all-or-nothing, commit them only on `call.completed` with `status: completed`.
- **Idle means no audio frames.** A caller that sends nothing, not even silence, is dropped after `IDLE_TIMEOUT_SECONDS`.
- **Silence suppression looks slow.** A source with Opus DTX sends about one byte every 0.4 s while quiet, which is below `MIN_AUDIO_BYTES_PER_SECOND`. Set it to `0` for such a source.
- **Cost.** Every second of audio sent spends Velma credits.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Changes are listed in [CHANGELOG.md](CHANGELOG.md).

## Links

- [Velma docs](https://docs.modulate.ai) · [PII/PHI Redaction](https://docs.modulate.ai/get-started/pii) · [Streaming API](https://docs.modulate.ai/api-reference/redaction/streaming)
- Related Modulate repos: [VoicePII-Bench-EN](https://github.com/modulate-ai/VoicePII-Bench-EN) · [velma-browser-streaming-example](https://github.com/modulate-ai/velma-browser-streaming-example) · [velma-mcp](https://github.com/modulate-ai/velma-mcp)

## Licence

MIT. See [LICENSE](LICENSE). Velma is a trademark of Modulate. The test clips are CC-BY-4.0, see [SOURCES.md](src/redaction_gateway/fixtures/SOURCES.md).
