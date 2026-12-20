# Development Voice Test Mode and the voice stack decision

Status: development only. Phase 17 remains `implementation_in_progress`.

## Why

Owner speaker enrollment and verification repeatedly blocked the basic
product: launch Sam, say "Sam", hear a greeting, ask a question and hear the
answer. Development Voice Test Mode takes owner *speaker identity* off that
path, visibly and only on development builds, so the basic loop can be
exercised and fixed first.

## What it is

* Enabled ONLY by trusted startup configuration:
  `VOICE_IDENTITY_MODE=development_bypass`. The packaged app passes it only
  when the shell was compiled with `SAM_DEV_VOICE_IDENTITY_BYPASS=1`:

      desktop/scripts/build-release.sh --dev-voice-test-mode

  An ordinary `build-release.sh` explicitly unsets the variable, so a stray
  environment value cannot compile it in. No route, model response, prompt,
  tool output, web content or guest can turn it on (tests:
  `tests/test_dev_voice_test_mode.py`, `sidecar.rs` `dev_voice_tests`).
* Always visible: a "Voice test mode" badge on Home, a "Development voice
  identity bypass enabled" panel in Settings → Voice and a row in
  Settings → About, `voice_identity_mode` in `/status`, and
  `Identity mode: DEVELOPMENT_BYPASS` in Voice diagnostics.
* Bypasses ONLY the owner speaker decision for the wake phrase and ordinary
  voice turns. The short "Sam" clip is never used for speaker identity.
* Voice activation and "Sam speaks responses" default ON for the running
  session only; they are never written to the durable owner settings.
  External (cloud) speech consent is never defaulted on.

## What it never changes

* PermissionEngine stays the sole authority; owner grants are identical with
  and without the mode (tested). The conversation agent has no tools.
* An unverified voice can never satisfy a confirmation: confirmation ids are
  dropped for bypassed turns (tested).
* Career SUBMIT/SEND remain unavailable; DELETE, credentials, step-up, owner
  proofs, external messages and computer control are untouched.
* Guest Mode: while a guest session is active the real speaker decision runs,
  so a guest stays a guest (tested).
* Owner enrollment, the Keychain profile store and verification code are kept
  unchanged for later re-enablement.

## Voice stack decision (2026-12-19)

Evaluated for a reliable, simple, local, easy-to-package "Sam" wake word:

| Option | Result |
| --- | --- |
| Picovoice Porcupine | Rejected: needs an AccessKey/account; free-tier keys stopped working after 2026-06-30. |
| LiveKit wakeword | Local runtime is good, but a custom "Sam" model needs training with LiveKit Inference TTS (credentials). Not simpler today. |
| openWakeWord | Custom-word training toolchain is pinned to 2022-era dependencies and widely reported broken; no maintained "Sam" model. |
| Apple Speech (SpeechAnalyzer) | On-device transcription, not keyword spotting; needs a Swift bridge into Tauri. No gain over the existing local recognizer. |
| **Existing Silero VAD + local faster-whisper + text match** | **Kept.** Already packaged, local, no account, supports "Sam" and "سام" by name, and was proven to capture real speech. |

Change made for latency: the wake check uses a dedicated pinned
`faster-whisper-base` recognizer (4 threads): about 0.4 s per clip on this
Mac, versus about 2 s for `small` on 2 threads. Conversation keeps `small`,
now with half the cores (2–8 threads, about 1.2 s on 8).

Microphone capture stays in the WebView (getUserMedia + AudioWorklet) unless
the real-Mac microphone smoke test shows it failing. A native (Rust/cpal)
capture path is the fallback, not the default.

## Deferred: PRODUCTION OWNER VOICE SECURITY

Follow-up hardening task, required before this mode can be removed and any
release ships. Not part of the basic-voice milestone:

* Re-evaluate the SpeechBrain ECAPA identity (and WeSpeaker) on real
  recordings from this Mac.
* Verify identity from a longer first utterance or accumulated multi-turn
  confidence — never from the short wake clip.
* Evaluate dedicated speaker-verification engines and any Apple-supported
  identity options.
* Multi-sample / multi-turn enrollment and confidence.
* Anti-spoofing and replay protection.
* Security/phase review of when Development Voice Test Mode is removed.
