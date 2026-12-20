# Sam's natural voice and AI model (Phase 17 upgrade)

Status: implementation in progress on `voice/dev-test-mode`. Phase 17 stays
`implementation_in_progress`.

## 1. What changed in how Sam speaks

| Area | Before | Now |
|---|---|---|
| When speech starts | After the whole answer was generated | **Streamed:** Claude's answer arrives token by token. A punctuation-aware phrase buffer (`sam/voice/speaking_style.py`) turns it into sentences, and each sentence becomes a speech ticket while Sam is still thinking. |
| Spoken style | The written reply, read aloud | A voice style policy tells the model to be concise and conversational. `spoken_text()` also removes Markdown, code, URLs and `[S1]` citation tags before speaking. |
| Citations | n/a | Shown under the answer (Home and History). **Never read aloud.** |
| Speed | Fixed at 180 wpm | Owner choice: Relaxed 165, Natural 182, Brisk 200 wpm. Rust clamps the value to 150–210, and it is only ever a number. |
| Voice | Samantha (compact) only | Samantha by default, or an optional premium natural voice (ElevenLabs), by the owner's choice. |
| Interrupting | Manual Stop | Manual Stop on every reply. Each phrase is a separate ticket, so Stop takes effect immediately. Barge-in by voice is not enabled yet (see limitations). |

The working loop is unchanged and remains the backup path: wake word → listen → local STT → LLM → TTS. When a turn isn't streamed (Guest Mode, commands, errors), Sam speaks the final reply as before.

## 2. Voice provider decision matrix (researched 2026-12-19)

Priorities, in order: naturalness, latency, macOS integration, streaming, privacy, cost, Persian + English.

| | **macOS local (Samantha)** | **ElevenLabs** (`eleven_v4_turbo`) | OpenAI speech | Azure Neural |
|---|---|---|---|---|
| Naturalness | Fair (compact voice) | **Best**: expressive, conversational | Good | Good |
| Time to first audio | **~0 ms network**, instant | ~150 ms | 300–600 ms | ~200–400 ms |
| macOS integration | Native `say`, offline | HTTPS (MP3) | HTTPS | HTTPS |
| Streaming | n/a (per phrase) | HTTP + WebSocket | HTTP | WebSocket |
| Privacy | **Text never leaves the Mac** | Text sent to the vendor; zero-retention only on Enterprise | Text sent | Text sent |
| Cost | **Free** | Usage-based (about $0.04 per 1K characters) | Usage-based | Free F0 tier (0.5M chars/month), then usage-based |
| Persian | No (compact voices) | Yes | Yes | Yes (`fa-IR-DilaraNeural`, `fa-IR-FaridNeural`) |
| Status | **Default and offline backup** | **Implemented as the optional premium voice** | Not used: `/v1/audio/speech` models are deprecated (shutdown 2027-01-06) | Not implemented (candidate for a free Persian voice) |

Decision: `SamVoiceProvider` = `LOCAL_MACOS` (default, free, private, offline) and `PREMIUM_REALTIME` (ElevenLabs, opt-in). The vendor is never an authorization boundary:

* The PermissionEngine still authorizes every synthesis (SPEECH_SYNTHESIS SEND).
* Choosing premium requires **separate external-speech consent**.
* PRIVATE and SECRET text is never sent. Guest Mode never gets owner speech.
* One request per phrase, with no retry and no other vendor. If ElevenLabs fails (network, credits, key), the **same authorized text is spoken by the local voice** (`local_voice_fallback`). Local is strictly more private.
* No paid provider is ever enabled automatically.

### Turning on the premium voice (owner only)

1. Create an ElevenLabs API key in your own account (usage-based billing).
2. Store it in the macOS Keychain. The key never goes into a file, log, Memory or the model:

   ```
   PYTHONPATH=src .venv/bin/python -m sam.system.cli secret-set elevenlabs_api_key
   ```
3. Optional, development backend only: set `ELEVENLABS_VOICE_ID` (20 letters or digits). Sam.app uses the default ElevenLabs voice.
4. Restart Sam. In **Settings → Sam Voice**, choose *Premium natural voice*, then allow external speech.

Endpoint: pinned to `https://api.elevenlabs.io/v1/text-to-speech/{voice}`. There are no redirects or proxies, the key appears only in the `xi-api-key` header, and error bodies are never read.

## 3. AI model: strongest available Claude, named modes

Probed on this Mac (Claude CLI 2.1.353, subscription; `apiKeySource: none`):

| Mode | Model | Effort | Backup (same subscription) | 3-sentence answer |
|---|---|---|---|---|
| Fast | Claude Haiku 5.5 | low | — | ~2.1 s |
| **Balanced** (default) | **Claude Opus 5.5** | medium | Claude Sonnet 5.5 | ~2.6 s |
| Deep | Claude Opus 5.5 | high | Claude Sonnet 5.5 | slower |

* Claude Fable 5.2 answered too, but Anthropic documents that it may bill **usage credits** on subscription plans, so it is never selected.
* The served model is **attested** from the CLI's init event, both when streaming and in the final result. A reply from a model outside the chosen mode is refused (`model_not_selected`) and is never spoken.
* The owner picks the mode in **Settings → AI model**. The webview can send only `fast | balanced | deep`, never a model id.
* Cost label: *Included in your subscription: no usage-based billing.*

## 4. Cost transparency

| Component | Default | Class |
|---|---|---|
| LLM | Claude subscription (Opus 5.5) | SUBSCRIPTION |
| Speech-to-text | Local Whisper (on this Mac) | LOCAL / FREE |
| Text-to-speech | Samantha (on this Mac) | LOCAL / FREE |
| Text-to-speech (optional) | ElevenLabs, only if you add a key and choose it | USAGE-BASED |
| Embeddings (Library search) | multilingual-e5-small, on this Mac | LOCAL / FREE |
