<p align="center">
  <img src="docs/banner.png" alt="Voice redaction gateway: only redacted audio and text leave the call" width="100%">
</p>

<p align="center">
  <img alt="Python 3.11+" src="https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white">
  <img alt="WebSocket" src="https://img.shields.io/badge/WebSocket-gateway-1b1917">
  <img alt="Modulate Velma" src="https://img.shields.io/badge/Modulate-Velma-E5483D">
  <img alt="61 tests" src="https://img.shields.io/badge/tests-61%20passing-1C9A68">
  <img alt="MIT licence" src="https://img.shields.io/badge/licence-MIT-lightgrey">
</p>

# Voice redaction gateway

A small Python service that sits between a live call (or a voice agent) and everything downstream, and lets **only redacted audio and text through**.

Audio goes to [Modulate Velma](https://docs.modulate.ai/get-started/pii) streaming PII/PHI redaction. The gateway hands the redacted transcript and the redacted audio, with the sensitive ranges silenced, to your sinks: the caller, files, a webhook, an LLM. If Velma errors, closes the stream, stalls or sends something the gateway cannot trust, **the gateway stops all output for that call**.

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

Needs Python 3.11+ and [uv](https://docs.astral.sh/uv/) (plain `pip` works too).

```bash
git clone https://github.com/Infrasity-Labs/modulate-repo-6.git
cd modulate-repo-6
uv sync --extra dev        # or: python -m venv .venv && .venv/bin/pip install -e '.[dev]'

uv run gateway-replay fixtures/audio/PLN-01.mp3
```

The replay starts the real gateway and a **mock Velma**, then streams a recorded call through the WebSocket as a caller would.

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

Watch it fail closed: `uv run gateway-replay fixtures/audio/PLN-01.mp3 --scenario drop`

```text
  [  0.0s] speaker 1 (en): Hi, thanks for picking up.
call 8ad390013f65 blocked: velma_unavailable (Velma closed the stream with code 1011)
  BLOCKED (velma_unavailable): the gateway stopped all output for this call
```

<p align="center">
  <img src="docs/screenshots/shot-blocked.png" alt="gateway-replay: Velma drops the stream, the gateway blocks the call" width="92%">
</p>

Other mock scenarios: `error`, `credits`, `auth`, `capacity`, `stall`, `binary_orphan`, `missing_binary`, `tag_content`, `unknown_type`, and `leak` (a value left in the text, on purpose). The mock follows Velma's documented frames and close codes and never analyses audio.

## Run it for real

You need a Velma API key from [platform.modulate.ai](https://platform.modulate.ai/signup-request).

```bash
cp .env.example .env     # set VELMA_API_KEY, optionally GATEWAY_TOKEN, WEBHOOK_URL, LLM_BASE_URL
uv run redaction-gateway
uv run gateway-replay fixtures/audio/PLN-01.mp3 --url ws://127.0.0.1:8080/ws --token <GATEWAY_TOKEN>
```

Point your voice stack at the gateway, and let the next system read the gateway's output. Add `--velma live` to `gateway-replay` to run a clip against the real API in-process (spends credits).

Docker: `docker build -t redaction-gateway . && docker run --env-file .env -p 8080:8080 -v gateway:/data redaction-gateway`

## How it works

```mermaid
flowchart LR
    A["Caller or voice agent"] -->|"WebSocket /ws<br/>audio + token"| B["Gateway"]
    B -->|"same bytes<br/>api_key in query"| C["Velma streaming<br/>PII/PHI redaction"]
    C -->|"utterance JSON + MP3 clip,<br/>done"| D["Pairing<br/>parser"]
    D --> E{"Guard"}
    E -->|"redacted only"| F["Caller echo"]
    E -->|"redacted only"| G["Files"]
    E -->|"redacted only"| H["Webhook"]
    E -->|"redacted only"| I["LLM hand-off"]
    E -.->|"counts and timings"| J[("Audit log<br/>SQLite")]
```

1. **Connect.** The caller opens `/ws?token=...`. Audio parameters are checked against Velma's rules before a Velma connection is spent.
2. **Stream.** Audio is forwarded to Velma unchanged. It goes nowhere else: no sink, log or database row ever receives it.
3. **Pair.** Velma sends an `utterance` JSON frame, followed by a binary MP3 frame **only when** `redacted_audio` is not null. The parser holds the utterance until its audio arrives.
4. **Check and release.** Types, timings and tags are validated, and every message is rebuilt from checked fields. A tag that carries content (`<pii:ssn>123-45-6789</pii:ssn>`) is a failure, not a pass-through. Each sink then gets the paired event.
5. **Finish.** After `done`, sinks are told how the call ended. The LLM hand-off runs only for completed calls.

**Caller protocol.** Send binary audio frames, then an empty text frame (`""`). Raw audio (`mulaw`, `s16le`...) needs `audio_format`, `sample_rate` and `num_channels` in the URL, containers (`mp3`, `wav`...) must not send the last two, same as [Velma](https://docs.modulate.ai/api-reference/redaction/streaming). Optional: `language`, and `realtime=false` when streaming faster than real time. Redaction padding is a server setting callers cannot change.

| Gateway sends | Meaning |
| - | - |
| `{"type":"ready","call_id":"..."}` | Velma is connected |
| `{"type":"utterance",...,"redacted_audio":{...}\|null}` | Redacted text. A binary MP3 frame follows only when `redacted_audio` is not null |
| `{"type":"done",...,"trailing_redacted_audio":{...}\|null}` | End of call. A binary MP3 frame follows only when it is not null |
| `{"type":"blocked","reason":"..."}` | The guard tripped. Nothing follows. The socket closes with `4500` |

This is Velma's own frame shape, so a client written for Velma works against the gateway. Concatenate the binary frames in order to get the redacted MP3.

## When redaction fails

There is one policy: **stop**. Each failure has a name so you can alert on it. It appears in the `blocked` message, the audit log and the webhook.

| Reason | Triggered by |
| - | - |
| `velma_unavailable` | Connect fails or times out, close `1011`, the stream drops |
| `velma_auth` | Close `4001`, `4003`, `4004`, or HTTP 401/403 |
| `velma_credits` | Close `4029` (out of credits) or `4031` (monthly limit) |
| `velma_capacity` | Close `4030`, or no free local stream slot within `CAPACITY_WAIT_SECONDS` |
| `velma_error` | An `error` message followed by a close code not listed here |
| `bad_audio` | Close `1003` |
| `bad_params` | The caller's audio parameters break Velma's rules. Velma is never contacted |
| `protocol` | A binary frame nobody announced, audio announced and not sent, an unknown message type, a malformed field, a tag carrying content, anything after `done` |
| `stall` | No `done` within `DONE_TIMEOUT_SECONDS` of the caller ending the audio |
| `backlog` | Caller audio piled up past `MAX_BUFFERED_CHUNKS` while Velma was slow |

- The guard is the only path to a sink. Once it trips, a late frame or a retry cannot push output past it.
- Output released before the trip was redacted and stays released. Nothing after the trip is released.
- The webhook still gets `call.completed` with `status: blocked` (no content). The LLM hand-off is skipped.
- A failing sink (a dead webhook, a full disk) is logged as `sink_error` and does not stop the others. It never receives anything unredacted.

## The leak test

`gateway-leaktest` is the check that fails the build. It streams the ten fixture clips (a slice of [VoicePII-Bench-EN](https://github.com/modulate-ai/VoicePII-Bench-EN), one planted value per clip) through a real gateway and searches everything the value could end up in: what the caller received, files, webhook bodies, LLM requests, the audit database, the logs, and with `--check-audio` the redacted audio re-transcribed by Velma.

A value is leaked if it appears whole (ignoring case, spacing and punctuation), if its digits appear in a run of four or more, or if a name or identifier only the value uses appears. A clip with **no redaction tag at all** also fails, so a gateway that removed nothing cannot pass silently.

```bash
uv run gateway-leaktest                                    # mock Velma, exit 0 or 1
uv run gateway-leaktest --scenario leak --clips PLN-01     # proves it fails when a value comes out
VELMA_API_KEY=... uv run gateway-leaktest --velma live --speed 1 --check-audio --report results/live-leaktest.json
```

<p align="center">
  <img src="docs/screenshots/shot-leaktest.png" alt="gateway-leaktest against live Velma: 10 clips, 0 leaks" width="92%">
</p>

Add `uv run gateway-leaktest` to CI. With the mock it tests the gateway. With `--velma live` it tests Velma's redaction on your key.

## Configuration

Everything is an environment variable. [`.env.example`](.env.example) lists them all. The main ones:

| Variable | Default | Purpose |
| - | - | - |
| `VELMA_API_KEY` | required | Velma key |
| `GATEWAY_TOKEN` | random | Callers and the audit API need it. A random one is printed at startup if unset |
| `VELMA_MAX_STREAMS` | `3` | Local cap on concurrent Velma streams. Velma's default is 3 per model |
| `START_REDACTION_PADDING_MS` / `END_REDACTION_PADDING_MS` | `100` / `0` | Extra silence around each redacted range. Raise the end padding if trailing syllables survive |
| `OUT_DIR` | `out` | Transcripts, redacted MP3 and LLM summaries per call. Empty turns the file sink off |
| `WEBHOOK_URL`, `WEBHOOK_SECRET` | empty | One JSON POST per utterance and call end, no audio. HMAC-SHA256 in `X-Gateway-Signature` |
| `LLM_BASE_URL`, `LLM_MODEL`, `LLM_API_KEY` | empty | Hand the redacted transcript of a finished call to an OpenAI-compatible `/chat/completions` |
| `DONE_TIMEOUT_SECONDS` | `20` | How long Velma has to send `done` after the audio ends |
| `DB_PATH` | `gateway.db` | Audit log |

**Audit log.** SQLite. Per utterance: id, timings, speaker, language, character count, tag counts by category, audio window and lag. Never text, never audio. Read it with `GET /api/calls`, `/api/calls/{id}` and `/api/stats` (token required) and `GET /healthz`. Velma's streaming endpoint returns no `redaction_ranges` (only batch does), so the log holds tag counts and clip windows instead.

**Security.** The Velma key lives in `.env` or the environment, is never logged, and is scrubbed from every error. Callers and the audit API need the token, compared in constant time. Sign-check webhooks with `X-Gateway-Signature`. Rotate any key pasted into a chat, ticket or commit.

## Project layout

| File | Role |
| - | - |
| `src/redaction_gateway/protocol.py` | Pairing of Velma's JSON and binary frames, tag checks. Pure code, no I/O |
| `src/redaction_gateway/guard.py` | The fail-closed guard. The only path to a sink |
| `src/redaction_gateway/session.py` | One call: audio queue, Velma stream, watchdog |
| `src/redaction_gateway/velma.py` | Velma client, parameter rules, close-code mapping, stream pool |
| `src/redaction_gateway/sinks.py` | Caller echo, files, webhook, LLM hand-off |
| `src/redaction_gateway/app.py`, `store.py` | `/ws` and `/api/*`, SQLite audit log |
| `src/redaction_gateway/leak.py`, `leaktest.py` | Leak detection and the CLI that fails the build |
| `src/redaction_gateway/mock_velma.py`, `replay.py` | Mock Velma and the replay CLI |
| `fixtures/` | Ten VoicePII-Bench-EN clips, see [fixtures/SOURCES.md](fixtures/SOURCES.md) |

## Tests

```bash
uv run pytest -q
```

61 tests in about 20 seconds, no network: frame pairing, parameter rules, the guard's invariant (nothing delivered after a trip), leak detection, and end-to-end calls through the real HTTP and WebSocket stack against the mock Velma, including nine failure scenarios that must stop all output with no planted value in any sink.

## Verification status

| Verified | How |
| - | - |
| Pairing, parameter rules, guard, config, leak detection | Unit tests |
| Ingest, every sink, every failure path, audit log | End-to-end tests against a **mock** Velma that follows the documented frames and close codes |
| **Live Velma streaming redaction** (MP3 input) | `gateway-leaktest --velma live --speed 1 --check-audio`, all 10 clips, 2026-12-09, New Delhi, India: 0 of 10 planted values came out anywhere, including the re-transcribed redacted audio, and all 10 clips had a redaction tag |
| **Live latency** | Lag after the end of speech over 19 utterances: p50 1062 ms, p95 1629 ms, max 1658 ms. It includes Velma ending the utterance at a pause. Report: [results/live-leaktest.json](results/live-leaktest.json) |
| **A bad key** | Velma closes with `4001`, mapped to `velma_auth`, the caller is told `blocked`, nothing is released |

| Not yet verified | Why |
| - | - |
| Accuracy beyond ten clips | One value per clip proves the pipeline, not detection quality. Run your own audio |
| Phone and noisy audio | The fixtures are clean synthetic speech |
| Live credits, capacity, `1011` and stall failures | Exercised against the mock only |
| Concurrency above 3 | Needs a key with a raised cap |

Velma named categories differently from the mock (`<pii:professional_license>`) and split `my spouse Anna Kowalski` into `firstname`, `lastname` and `beneficiary` tags, leaving the word "spouse" in the text.

## Limits

- **Redaction is probabilistic.** All entity types Velma detects are redacted. Per-entity choice is not available.
- **Padded ranges.** Silenced audio can be wider than the words (defaults: 100 ms before, 0 after).
- **Up to 100 ms shorter.** When under 100 ms of audio trails the last utterance, Velma does not return it.
- **Partial output after a trip.** Utterances released before a failure stay released. For all-or-nothing, commit them only on `call.completed` with `status: completed`.
- **Cost.** Every second of audio sent spends Velma credits.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Changes are listed in [CHANGELOG.md](CHANGELOG.md).

## Links

- [Velma docs](https://docs.modulate.ai) · [PII/PHI Redaction](https://docs.modulate.ai/get-started/pii) · [Streaming API](https://docs.modulate.ai/api-reference/redaction/streaming)
- Related Modulate repos: [VoicePII-Bench-EN](https://github.com/modulate-ai/VoicePII-Bench-EN) · [velma-browser-streaming-example](https://github.com/modulate-ai/velma-browser-streaming-example) · [velma-mcp](https://github.com/modulate-ai/velma-mcp)

## Licence

MIT. See [LICENSE](LICENSE). Velma is a trademark of Modulate. The test clips are CC-BY-4.0, see [fixtures/SOURCES.md](fixtures/SOURCES.md).
