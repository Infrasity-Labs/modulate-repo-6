# Changelog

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
