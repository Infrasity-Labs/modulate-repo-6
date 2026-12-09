<p align="center">
  <img src="docs/banner.png" alt="Voice redaction gateway: only redacted audio and text leave the call" width="100%">
</p>

<p align="center">
  <img alt="Python 3.11+" src="https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white">
  <img alt="WebSocket" src="https://img.shields.io/badge/WebSocket-gateway-1b1917">
  <img alt="Modulate Velma" src="https://img.shields.io/badge/Modulate-Velma-E5483D">
  <img alt="59 tests" src="https://img.shields.io/badge/tests-60%20passing-1C9A68">
  <img alt="MIT licence" src="https://img.shields.io/badge/licence-MIT-lightgrey">
</p>

# Voice redaction gateway

A small Python service that sits between a live call (or a voice agent) and everything downstream, and lets **only redacted audio and text through**.

Audio goes to [Modulate Velma](https://docs.modulate.ai/get-started/pii) streaming PII/PHI redaction. The gateway hands the redacted transcript and the redacted audio, with the sensitive ranges silenced, to your sinks: the caller, files, a webhook, an LLM. If Velma errors, closes the stream, stalls or sends something the gateway cannot trust, **the gateway stops all output for that call**. [Live results](#live-results) from a run against the real API are below.

> **Demo only.** Redaction is a model's estimate. It can miss a value or silence more than the value. Treat this as a starting point and run [the leak test](#the-leak-test) on your own audio before you rely on it.

<p align="center">
  <a href="#try-it-in-two-minutes-no-keys">Try it</a> ·
  <a href="#run-it-for-real">Real calls</a> ·
  <a href="#how-it-works">How it works</a> ·
  <a href="#the-caller-protocol">Protocol</a> ·
  <a href="#when-redaction-fails">Failures</a> ·
  <a href="#the-leak-test">Leak test</a> ·
  <a href="#configuration">Configuration</a> ·
  <a href="#verification-status">Status</a>
</p>

## What it does

| Stage | What happens |
| - | - |
| Caller audio arrives | Sent to Velma and **nowhere else**. The gateway never writes it, logs it or forwards it |
| Velma returns an utterance | The redacted text and the redacted MP3 clip are paired, checked, and released together |
| Output is released | To the caller, files, webhook and LLM hand-off, in that order, as redacted output only |
| Anything goes wrong | The guard trips. No more output reaches any sink. The caller is told `blocked`, and the reason is logged |
| A build runs | `gateway-leaktest` plants known values in test audio and fails if any come out |

Under the hood the gateway rebuilds every message from checked fields, so a field Velma adds in future is not passed on by accident. A redaction tag that carries content (for example `<pii:ssn>123-45-6789</pii:ssn>`) is treated as a failure, not forwarded.

## Try it in two minutes, no keys

Needs Python 3.11+ and [uv](https://docs.astral.sh/uv/) (plain `pip` works too).

```bash
git clone https://github.com/Infrasity-Labs/modulate-repo-6.git
cd modulate-repo-6
uv sync --extra dev        # or: python -m venv .venv && .venv/bin/pip install -e '.[dev]'

uv run gateway-replay fixtures/audio/PLN-01.mp3
```

The replay starts the real gateway, a local webhook and LLM receiver, and a **mock Velma**, then streams a recorded call through the WebSocket exactly as a caller would.

```text
Mock Velma, scenario 'redact'. It returns scripted redactions and silent audio, it does not analyse the audio.
Replaying PLN-01.mp3 (9.7s) at x4

  [  0.0s] speaker 1 (en): Hi, thanks for picking up.
  [  1.8s] speaker 1 (en): My license number is <pii:professional_license_number></pii:professional_license_number>, could you confirm that's correct?
  [  6.4s] speaker 1 (en): Let me know if you need anything else from me.

Result: 3 utterances, 1 redactions {'professional_license_number': 1}, 88173 bytes of redacted audio
Wrote redacted.mp3
```

<details>
<summary><b>Watch it fail closed</b></summary>

```bash
uv run gateway-replay fixtures/audio/PLN-01.mp3 --scenario drop     # Velma drops the stream after one utterance
```

```text
  [  0.0s] speaker 1 (en): Hi, thanks for picking up.
call 8ad390013f65 blocked: velma_unavailable (Velma closed the stream with code 1011)
  BLOCKED (velma_unavailable): the gateway stopped all output for this call
```

The caller got one redacted utterance before the failure and nothing after it. The webhook got that utterance and a `call.completed` event with `status: blocked`. The LLM hand-off was skipped.

Other scenarios: `error`, `credits`, `auth`, `capacity`, `stall`, `binary_orphan` (audio with no announcing frame), `missing_binary` (audio announced, never sent), `tag_content` (a tag with the value inside), `unknown_type`. The mock follows Velma's documented frames and close codes. It never analyses the audio.

</details>

<details>
<summary><b>More things to try</b></summary>

```bash
uv run gateway-replay fixtures/audio/BT-01.mp3 --keep ./kept       # keep files and audit db from the run
uv run gateway-replay fixtures/audio/PLN-01.mp3 --speed 1          # real time, so lag figures mean something
uv run gateway-replay fixtures/audio/PLN-01.mp3 --velma live       # real Velma, spends credits
uv run gateway-replay fixtures/audio/BT-01.mp3 --scenario leak     # a value left in the transcript, on purpose
```

**Run the real server against a standalone mock** and point any WebSocket client at it:

```bash
uv run mock-velma-redaction --scenario redact &                    # port 9100
export VELMA_API_KEY=mock-key GATEWAY_TOKEN=demo
export VELMA_STREAM_URL=ws://127.0.0.1:9100/api/velma-2-pii-phi-redaction-streaming
uv run redaction-gateway &                                         # ws://127.0.0.1:8080/ws
uv run gateway-replay fixtures/audio/PLN-01.mp3 --url ws://127.0.0.1:8080/ws --token demo
```

</details>

## Run it for real

You need a Velma API key from [platform.modulate.ai](https://platform.modulate.ai/signup-request).

```bash
cp .env.example .env     # set VELMA_API_KEY, optionally GATEWAY_TOKEN, WEBHOOK_URL, LLM_BASE_URL
uv run redaction-gateway
```

The gateway prints its WebSocket URL and token. Point your voice stack at it instead of at the next system in line, and let the next system read the gateway's output.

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

1. **Connect.** The caller opens `/ws` with a token and, for raw audio, its format. The gateway checks the parameters against Velma's rules before spending a connection.
2. **Stream.** Audio is forwarded to Velma unchanged. Velma's WebSocket authenticates through the query string, so the key never appears in logs or errors.
3. **Pair.** Velma sends an `utterance` JSON frame, followed by a binary MP3 frame **only when** `redacted_audio` is not null. The parser holds the utterance until its audio arrives.
4. **Check.** Types, timings and tags are validated. Anything unexpected raises, and the guard trips.
5. **Release.** Each sink receives the paired event. The audit log gets the timings and the tag counts.
6. **Finish.** After `done`, sinks are told how the call ended. The LLM hand-off runs only for calls that completed.

## The caller protocol

Connect to `ws://host:port/ws?token=<GATEWAY_TOKEN>` (or send `Authorization: Bearer <token>`). A wrong token is refused before the WebSocket opens.

| Query parameter | Purpose |
| - | - |
| `audio_format`, `sample_rate`, `num_channels` | Needed for raw audio (`mulaw`, `s16le`...), forbidden for containers (`mp3`, `wav`, `ogg`...). Same rules as [Velma's](https://docs.modulate.ai/api-reference/redaction/streaming) |
| `language` | Optional ISO 639-1 hint. Omit to detect per utterance |
| `realtime` | Send `false` when streaming faster than real time, so the audit log skips lag for the call. Default `true` |

Redaction padding and diarization are **server settings**. A caller that sends `start_redaction_padding_ms=0` is ignored.

**Caller to gateway:** binary audio frames of any size, then an empty text frame (`""`) to end the audio.

**Gateway to caller:**

| Message | Meaning |
| - | - |
| `{"type":"ready","call_id":"..."}` | Velma is connected. Audio sent earlier is already queued |
| `{"type":"utterance","utterance":{...},"redacted_audio":{...}\|null}` | Redacted text. A binary MP3 frame follows **only when** `redacted_audio` is not null |
| `{"type":"done","duration_ms":...,"trailing_redacted_audio":{...}\|null}` | End of call. A binary MP3 frame follows only when `trailing_redacted_audio` is not null |
| `{"type":"blocked","reason":"..."}` | The guard tripped. Nothing follows. The socket closes with code `4500` |

This is Velma's own frame shape, so a client written for Velma works against the gateway. Concatenate the binary frames in order to get the redacted MP3.

## When redaction fails

There is one policy: **stop**. Each failure has a name so you can alert on it. The same name appears in the `blocked` message, the audit log and the webhook.

| Reason | Triggered by |
| - | - |
| `velma_unavailable` | Connect fails or times out, close `1011`, the stream drops |
| `velma_auth` | Close `4001`, `4003`, `4004`, or HTTP 401/403 |
| `velma_credits` | Close `4029` (out of credits) or `4031` (monthly limit) |
| `velma_capacity` | Close `4030`, or no free local stream slot within `CAPACITY_WAIT_SECONDS` |
| `velma_error` | An `error` message followed by a close code not listed above |
| `bad_audio` | Close `1003` |
| `bad_params` | The caller's audio parameters break Velma's rules. Velma is never contacted. The message carries a short explanation |
| `protocol` | A binary frame nobody announced, audio announced and not sent, an unknown message type, a malformed field, a tag carrying content, anything after `done` |
| `stall` | No `done` within `DONE_TIMEOUT_SECONDS` of the caller ending the audio |
| `backlog` | Caller audio piled up past `MAX_BUFFERED_CHUNKS` while Velma was slow |

What stopping means:

- The guard is the only way to a sink. Once it trips, a late frame, a slow task or a retry cannot push output past it.
- Output already released stays released. It was redacted when it left. Nothing after the trip is released.
- Sinks are told the call ended as `blocked` or `aborted`. The webhook still gets `call.completed` (no content). The LLM hand-off is skipped.
- A sink that fails (a dead webhook, a full disk) is logged as `sink_error` and does not stop the other sinks. It never receives anything unredacted, so it is not a leak.
- A caller that hangs up ends the call as `aborted`. A caller that sends an unexpected text frame is ignored.

## The leak test

`gateway-leaktest` is the check that fails the build. It streams the ten fixture clips (a slice of [VoicePII-Bench-EN](https://github.com/modulate-ai/VoicePII-Bench-EN), one planted sensitive value per clip) through a real gateway and then searches every place the value could end up:

| Surface | What is searched |
| - | - |
| Wire | Everything the caller received |
| Files | Transcripts, the redacted MP3, LLM summaries |
| Webhook bodies | Every POST the receiver got |
| LLM requests | Every request the hand-off made |
| Audit database | The whole SQLite file |
| Gateway logs | Everything logged during the run |
| Audio (`--check-audio`, live only) | The redacted MP3 re-transcribed by Velma batch STT |

A value counts as leaked if the whole value appears (ignoring case, spacing and punctuation, so `rn 448291` matches `RN-448291`), if its digits appear in a run of four or more, or if a word that only the value uses appears (`Kowalski` from `my spouse, Anna Kowalski`). A clip with **no redaction tag at all** also fails, so a silent pass cannot hide a gateway that removed nothing.

```bash
uv run gateway-leaktest                                    # mock Velma, exit 0 or 1
uv run gateway-leaktest --scenario leak --clips PLN-01     # proves it fails when a value comes out
VELMA_API_KEY=... uv run gateway-leaktest --velma live --speed 1 --check-audio --report results/live-leaktest.json
```

```text
Gateway leak test, Velma mock (scenario 'redact')
Mock Velma returns scripted redactions and silent audio. This run tests the gateway, not Velma.
10 clips, 91s of audio, speed x20, 3s wall time
Searched: wire (what the caller received), files (transcripts, LLM summaries), webhook bodies, LLM requests, audit database, gateway logs
Received by the sinks: 40 webhook calls, 10 LLM requests

clip     entity class                  planted value                tags  result
PLN-01   Professional License Number   RN-448291                       1  ok
A-04     Aliases                       Big Jules                       1  ok
AB-03    Account balances              $18,340.22                      1  ok
...
PASS: 0 leak(s)
```

Add it to CI as `uv run gateway-leaktest`. With the mock it tests the gateway's plumbing. With `--velma live` it tests Velma's redaction on your key, and `--speed 1` also prints how long each redacted utterance took to leave the gateway after the speech ended.

## Audit log and lag

SQLite (`DB_PATH`). Per call: status, reason, duration, utterance and redaction counts. Per utterance: id, timings, speaker, language, character count, **tag counts by category**, the audio window Velma returned, and lag. Never text, never audio.

| Endpoint | Returns |
| - | - |
| `GET /healthz` | Open streams and the cap. No token |
| `GET /api/calls`, `/api/calls/{id}` | Call list and one call's events. Token required |
| `GET /api/stats` | p50, p95 and max lag. Token required |

Lag is the time between the end of an utterance's speech and the gateway releasing it, measured from the first byte of caller audio. It is only recorded when audio arrives in real time, as on a live call or a replay at `--speed 1`. A caller that streams faster than real time adds `realtime=false` to the URL (the replay tools do this) and its lag is not recorded.

> **Not the same as `redaction_ranges`.** Velma's batch endpoint returns the silenced ranges. The streaming endpoint does not: it returns redacted text with tags and the audio window of each clip. The audit log therefore records tag counts and clip windows, not silenced ranges.

## Configuration

Everything is an environment variable. [`.env.example`](.env.example) lists them all. The main ones:

| Variable | Default | Purpose |
| - | - | - |
| `VELMA_API_KEY` | required | Velma key |
| `GATEWAY_TOKEN` | random | Callers and the audit API need it. A random one is printed at startup if unset |
| `VELMA_MAX_STREAMS` | `3` | Local cap on concurrent Velma streams. Velma's default is 3 per model |
| `START_REDACTION_PADDING_MS` / `END_REDACTION_PADDING_MS` | `100` / `0` | Extra silence around each redacted range. Raise the end padding if trailing syllables survive |
| `OUT_DIR` | `out` | Transcripts, redacted MP3 and LLM summaries per call. Empty turns the file sink off |
| `WEBHOOK_URL`, `WEBHOOK_SECRET` | empty | One JSON POST per utterance and per call end. HMAC-SHA256 in `X-Gateway-Signature` |
| `LLM_BASE_URL`, `LLM_MODEL`, `LLM_API_KEY` | empty | Hand the redacted transcript of a finished call to an OpenAI-compatible `/chat/completions` |
| `DONE_TIMEOUT_SECONDS` | `20` | How long Velma has to send `done` after the audio ends |
| `DB_PATH` | `gateway.db` | Audit log |

Velma allows 3 concurrent connections per model by default. The gateway enforces `VELMA_MAX_STREAMS` locally, so a fourth simultaneous call is blocked with `velma_capacity` straight away instead of being refused by Velma. Ask Modulate to raise your cap before raising this number.

## Security

- **Velma key.** Lives in `.env` (gitignored) or the environment. Velma's WebSocket URLs carry it in the query string, so the gateway never logs URLs and scrubs `api_key=` values from every error.
- **Callers.** `/ws` and `/api/*` need the token, compared in constant time. An empty configured token denies everything.
- **Raw audio.** Goes to Velma only. No sink, log or database row ever receives it.
- **Output.** Rebuilt from validated fields. Unknown fields from Velma are dropped, and a tag with content inside is a failure.
- **Logs and audit.** Call ids, counts, timings, reasons. No transcript text. The test suite asserts this against the database file.
- **Webhooks.** Signed when `WEBHOOK_SECRET` is set. Verify `X-Gateway-Signature` against the raw body.
- Rotate any key that has been pasted into a chat, ticket or commit.

## Project layout

| File | Role |
| - | - |
| `src/redaction_gateway/protocol.py` | Pairing of Velma's JSON and binary frames, tag checks. Pure code, no I/O |
| `src/redaction_gateway/guard.py` | The fail-closed guard. The only path to a sink |
| `src/redaction_gateway/session.py` | One call: audio queue, Velma stream, watchdog |
| `src/redaction_gateway/velma.py` | Velma stream client, parameter rules, close-code mapping, stream pool |
| `src/redaction_gateway/sinks.py` | Caller echo, files, webhook, LLM hand-off |
| `src/redaction_gateway/app.py` | `/ws`, `/api/*`, `/healthz` |
| `src/redaction_gateway/store.py` | SQLite audit log and lag figures |
| `src/redaction_gateway/leak.py`, `leaktest.py` | Leak detection and the CLI that fails the build |
| `src/redaction_gateway/mock_velma.py`, `harness.py`, `client.py`, `replay.py` | Mock Velma, in-process stack, caller, replay CLI |
| `fixtures/` | Ten VoicePII-Bench-EN clips and their manifest. See [fixtures/SOURCES.md](fixtures/SOURCES.md) |

## Tests

```bash
uv run pytest -q
```

60 tests in about 20 seconds, no network. They cover the frame pairing rules, Velma's parameter rules, the stream pool, the guard's invariant (nothing delivered after a trip), leak detection, and end-to-end calls through the real HTTP and WebSocket stack against the mock Velma: a clean call reaching every sink, nine failure scenarios each stopping all output with no value in any sink, stall, bad parameters, no free slot, wrong token, caller hang-up, a dead webhook, the audit API, and the leak test passing on clean output and failing on a planted leak.

## Verification status

| Verified | How |
| - | - |
| Pairing rules, parameter rules, guard invariant, config, leak detection | Unit tests |
| Ingest, pairing, every sink, every failure path, audit log, leak test | End-to-end tests and replays against a **mock** Velma that follows the documented frames and close codes |
| **Live Velma streaming redaction** with MP3 input | `gateway-replay` and `gateway-leaktest --velma live --speed 1 --check-audio` on all 10 fixture clips, 2026-12-09. Every clip came back with at least one redaction tag, and no planted value appeared on the wire, in files, webhooks, LLM requests, the audit database, the logs or the re-transcribed redacted audio. See [Live results](#live-results) |
| **A bad key** | Velma closes with `4001`, mapped to `velma_auth`, the caller is told `blocked`, nothing is released |

| Not yet verified | Why |
| - | - |
| Redaction accuracy beyond ten clips | Ten clips with one value each prove the pipeline, not detection quality. The audio check also cannot catch a value a transcriber hears wrongly. Run your own audio |
| Phone audio and noisy audio | The fixtures are clean synthetic speech. Test with your own recordings |
| Live failure modes other than a bad key | Credits, capacity, `1011` and stall are exercised against the mock only |
| Concurrency above 3 | Needs a key with a raised cap |

## Live results

`gateway-leaktest --velma live --speed 1 --check-audio`, 10 clips, 91 s of audio, run in real time on 2026-12-09 from a laptop over a consumer connection. Location: New Delhi, India.

| Result | Value |
| - | - |
| Planted values that came out, anywhere | 0 of 10 |
| Clips with at least one redaction tag | 10 of 10 |
| Lag after the end of speech (19 utterances) | p50 1062 ms, p95 1629 ms, max 1658 ms |

```text
clip     entity class                  planted value                tags  result
PLN-01   Professional License Number   RN-448291                       1  ok
A-04     Aliases                       Big Jules                       1  ok
AB-03    Account balances              $18,340.22                      1  ok
ADLN-02  AU Driver's license Number    1928374                         1  ok
ARC-01   Account Recovery Code         RC-8827-4491                    1  ok
BI-01    Beneficiary info              my spouse, Anna Kowalski        3  ok
BT-01    Blood Type                    O negative                      1  ok
C-02     Country                       Germany                         2  ok
CH-01    Criminal History              a misdemeanor DUI               1  ok
DI-01    Device IDs                    IMEI-359872104928371            1  ok
```

Notes from the run: Velma named categories differently from the mock (`<pii:professional_license>`, `<pii:account_balance>`), split `my spouse Anna Kowalski` into `firstname`, `lastname` and `beneficiary` tags, and left the word "spouse" in the text. Lag includes Velma ending the utterance at a pause. The full report is in [results/live-leaktest.json](results/live-leaktest.json).

## Limits

- **Redaction is probabilistic.** Velma redacts what the model detects. Currently every entity type it can detect is redacted, and per-entity choice is planned by Modulate, not available.
- **Padded ranges.** Silenced audio can be wider than the words. Defaults are 100 ms before and 0 after.
- **Up to 100 ms shorter.** When under 100 ms of audio trails the last utterance, Velma does not return it, so the redacted audio can be shorter than the input.
- **Partial output after a trip.** Utterances released before a failure were redacted and stay released. If you need all or nothing per call, use only the webhook's `call.completed` status to commit them.
- **Lag includes Velma's utterance detection.** An utterance is released after Velma ends it at a pause, so lag grows with long unbroken speech.
- **Cost.** Every second of audio sent spends Velma credits. When credits run out, `velma_credits` applies.
- **Text sinks only get text.** The webhook receives no audio. Use the file sink or the caller echo for audio.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Changes are listed in [CHANGELOG.md](CHANGELOG.md).

## Links

- [Velma docs](https://docs.modulate.ai) · [PII/PHI Redaction](https://docs.modulate.ai/get-started/pii) · [Streaming API](https://docs.modulate.ai/api-reference/redaction/streaming) · [Authentication and rate limits](https://docs.modulate.ai/guides/authentication)
- Related Modulate repos: [VoicePII-Bench-EN](https://github.com/modulate-ai/VoicePII-Bench-EN) · [velma-browser-streaming-example](https://github.com/modulate-ai/velma-browser-streaming-example) · [velma-mcp](https://github.com/modulate-ai/velma-mcp)

## Licence

MIT. See [LICENSE](LICENSE). Velma is a trademark of Modulate. The test clips are CC-BY-4.0, see [fixtures/SOURCES.md](fixtures/SOURCES.md).
