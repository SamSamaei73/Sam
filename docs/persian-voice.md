# Persian voice, natural speech and Knowledge storage

Status: implemented on branch `voice/dev-test-mode` (uncommitted). Phase 17 stays
`implementation_in_progress`. Measured on this Mac, 2026-12-20.

## 1. The Persian “dot dot” failure: root cause

There were two causes, both in voice selection. Persian text was never broken:

1. **The voice was chosen from the turn's language, not the reply's.** `SamSpeechService.queue`
   got `decision_lang.response_language`. When the turn resolved to `en` (or the preference was
   English) but Claude wrote Persian, the Persian text went to **Samantha**. Samantha has no Persian
   letters, so it drops every one of them and voices only the punctuation pauses. Rendering
   `سلام، من سام هستم. خوشحالم که صدات رو می‌شنوم.` gives 1.1 s of near-silence, and Sam's own
   Whisper transcribes it as `" ."`. That is the “dot dot”.
2. **There was no Persian voice at all.** macOS ships no fa-IR voice (`say -v '?'` lists only Arabic
   *Majed*). So a turn that did resolve to `fa` returned `SAM_VOICE_NOT_CONFIGURED`, and Sam said
   nothing.

The sanitizer, the sentence splitter, RTL punctuation and encoding were all checked and were not
the cause. The text reached TTS intact.

**Fix:**
- The voice now follows the **script of the text itself** (`speech_language`).
- A mixed reply is split **only at sentence boundaries** (`split_by_language`), and each language
  run uses the owner's voice for that language.
- Persian now has a real local voice.
- Persian text is never handed to Samantha. Without a Persian voice, Sam says so
  (`speech_language_unavailable`) instead of producing dots.

## 2. Persian TTS benchmark

The three test phrases were rendered with every engine I could run. Intelligibility is a
round-trip score: Sam's own local Whisper-small transcribes the audio. Whisper-small misspells
Persian homophones (for example خوشال for خوشحال), so the scores **understate** quality.
Listening samples are in the scratchpad `listening/` folder (paths are in the report).

| Engine | Ran here? | First audio (warm) | Total, 3 phrases | Size | Privacy | Cost | Licence |
|---|---|---|---|---|---|---|---|
| **tiny-ava v2, voice Mana** (local) | yes | 45–103 ms per phrase; 350 ms cold, including model load | ≈ 0.2 s for 11.8 s of audio (≈ 60× real time, 4 CPU threads) | 48 MB (TTS 34 MB + G2P 8.8 MB + EN lexicon 3.4 MB) | on device | free | weights CC BY 4.0 (attribution shown); G2P MIT; Mana data CC0 |
| tiny-ava, voice Parisa | yes | same | same | same | on device | free | **not offered**: Parisa's training-data licence is not stated |
| Azure fa-IR Dilara / Farid | **no key** | not measured | — | cloud | Microsoft: real-time TTS text and audio are not stored | F0 free tier, 0.5 M characters/month, 20 requests/min | Azure terms |
| ElevenLabs (v4 / v4-turbo / v3 only) | **no key** | ≈ 150 ms model time (vendor figure) | — | cloud | vendor | usage-based; free plan 10k characters, API access unclear | vendor terms |
| MOSS-TTS-Nano-Persian | **not run** | vendor: “a few seconds” per request | — | 576 MB fp32 pickle + 88 MB codec | on device | free | Apache-2.0 card, but the base repo says “not yet licensed for redistribution” |
| ParsVoice-XTTS | **not run** | — | — | 5.66 GB pickle, gated | — | — | **Coqui Public Model License (non-commercial)**: excluded |
| macOS Samantha | yes | — | voices only pauses | built in | on device | free | — |

Round-trip intelligibility (words recovered, out of 9 / 12 / 7):

- Parisa: 7 / 10 / 6
- Mana: 6 / 8 / 6
- voa_man, an undocumented male voice in the model (not offered): 6 / 8 / 5

The misses are almost all homophone spellings by Whisper (صدات / سدات, خوشحالم / خوشالم,
پروژه / پروجت). Numbers are spelled out in Persian before synthesis, so ۱۴۰۳ becomes
هزار و چهارصد و سه; the G2P silently drops raw digits. English names inside Persian use the
tiny-ava lexicon: common words are fine, and unusual names such as “README” are weaker.

Why MOSS-TTS-Nano was not executed: it needs PyTorch, a pickle checkpoint and
`trust_remote_code` custom modelling code. Running it would execute model-supplied code on the
owner's Mac, and the base licence is unclear. It also needs a reference voice and is described as
“emotionally flat”, with about 5 s per utterance.

## 3. Selected Persian voices

- **Local / offline (default): tiny-ava v2, voice Mana.**
  - Pinned to one Hugging Face commit (`spaces/mehdi-hf/tiny-ava-demo@32c6b378`). All five files
    are SHA-256 verified.
  - Installed only when the owner clicks **Install** in the Voice Lab.
  - Loaded through onnxruntime only: no pickle, no remote code, no PyTorch, no GPL espeak.
- **Cloud / free tier (optional): Azure AI Speech `fa-IR-DilaraNeural`** (or `FaridNeural`).
  - Needs the owner's own F0 key (Keychain `azure_speech_key`), a region chosen from a closed list
    in the Voice Lab, the voice chosen in the Voice Lab, and external-speech consent.
  - Never automatic: an unconfigured cloud choice falls back to local Mana, never to a paid voice.
- ElevenLabs Persian works only on `eleven_v4`, `eleven_v4_turbo` and `eleven_v3`. Sam no longer
  routes Persian to `eleven_multilingual_v2` or `eleven_flash_v2_5`, which do not support Persian.

Set up Azure (owner, Terminal):

```
PYTHONPATH=src .venv/bin/python -m sam.system.cli secret-set azure_speech_key
```

Then choose the region and voice in Settings → Sam Voice → Voice Lab.

## 4. English voice

- **Current:** macOS Samantha. Only the compact voice is installed, which is why it sounds robotic.
- **Added:** tiny-ava **Maya** (local, free, 37 ms per sentence).
  - Clear, and Whisper transcribed it word-perfectly, but it is a small model. Choose by ear in the
    Voice Lab.
- **Best free improvement that needs no code:** download *Zoe (Premium)* or *Ava (Premium)* in
  System Settings → Accessibility → Spoken Content → System voice → Manage Voices. A later change
  can let the Voice Lab select an installed Premium voice.
- **Cloud options:** Azure `en-US-AvaNeural` (free tier) and ElevenLabs (usage-based).
- **Not adopted:** Kokoro-82M (English only) needs GPL espeak-ng for phonemes, and OpenAI Realtime
  is a separately billed API. Neither is enabled.

## 5. Natural speaking policy (before any voice)

- Markdown, URLs and `[S1]` citation tags are stripped.
- Persian punctuation `، ؛ ؟` is kept.
- Unicode is normalised: NFC, Arabic ي / ك / ى to Persian ی / ک, no tatweel, no bidi controls, one
  ZWNJ at most and never next to a space.
- Persian numbers, percentages and decimals are spelled out in words.
- The streaming phrase buffer ends phrases at `. ! ? … ؟ ؛` and soft-splits at `، ؛ ,`.
- Speed uses native controls: tiny-ava `speed` (0.92 / 1.0 / 1.1), ElevenLabs
  `voice_settings.speed`, Azure SSML `prosody rate`, and macOS `say -r`.

## 6. Knowledge storage audit

### Before this change (verified in code)

- **Originals:** never stored. The webview reads the file and sends bytes; the backend never sees
  a path. After parsing, the bytes were discarded.
- **Storage:** metadata and chunks went to SQLite (`knowledge_documents`), and vectors to
  `knowledge_vectors`. The BM25 index is rebuilt from chunks at startup.
- **Bug found:** all chunks of one document were stored in one row capped at 2,000,000 characters.
  Any document with more than ~1.3 MB of extracted text (a long book) failed with `storage_error`.

### Now (`~/Library/Application Support/app.sam.desktop/`)

| What | Where |
|---|---|
| Original files (Sam-owned copies) | `knowledge/files/<resource_id>.<pdf\|docx\|txt\|md>` (directory 0700, files 0600). The owner's file name is kept only in the database. |
| Document metadata, checksum, processing state, pages, provenance | SQLite `sam.sqlite3`, table `knowledge_documents` (kind `resource`) |
| Extracted chunks (page / section provenance) | `knowledge_documents` (kind `chunks`), split into ordered parts of at most 1.5 MB each, so large books persist |
| Embeddings | `knowledge_vectors` (chunk_id, resource_id, model, text_sha256, 384-d vector) |
| Keyword (BM25) index | in memory, rebuilt deterministically from chunks at startup |
| Preview | derived from stored chunks; no separate cache |

Other tables in the schema (V6): `schema_migrations`, `documents`, `memory_documents`,
`knowledge_documents`, `knowledge_vectors`, `external_attempts`, `audit_events`, `owner_settings`,
`revoked_bootstrap_grants`, `allowed_folders`.

- **Import:** the copy is written atomically (private temp file, fsync, rename, directory fsync)
  before the database records are saved. A failed import removes the copy.
- **Delete** (owner confirmation required) removes:
  - Sam's copy of the file
  - the metadata
  - every chunk part
  - every vector
  - the index entries

  It never touches the owner's source file, because Sam never knows its path. A startup sweep
  removes any copy whose document no longer exists (an interrupted delete).
- **Replace:** only after the new version is stored and searchable, the old version's copy,
  chunks, vectors and index entries are removed. If the new version fails, the old one stays live.
- **Backups:** `sam.system.cli backup` covers the database. The `knowledge/files` copies are not in
  backups yet. Chunks still let Sam answer, but the originals would need re-importing after a
  restore.

## 7. Optional Supabase sync (proposal only; not implemented, not required)

The local database stays the source of truth. Sync would be an explicit owner opt-in for backup or
multi-device use:

- **Storage:**
  - one private bucket per owner (`knowledge-<owner uuid>`); no public URLs
  - short-lived signed URLs, issued server-side only
  - files encrypted on the Mac before upload (XChaCha20-Poly1305, key in the macOS Keychain), so
    Supabase stores only ciphertext
- **Postgres:**
  - `documents` (id, owner_id, title, type, checksum, version, updated_at, deleted_at)
  - `chunks` (document_id, seq, page, section, text: ciphertext or plaintext, as the owner chooses)
- **pgvector:**
  - `chunk_embeddings(vector(384))` with HNSW
  - only if the owner accepts server-side semantic search; otherwise vectors stay local
- **RLS:** `owner_id = auth.uid()` on every table and on the bucket.
- **Credentials:** the service-role key never reaches the app or the frontend. The desktop app uses
  the owner's own session; any service key lives server-side only.
- **Versioning:** per-document version counter plus checksum. On conflict the last writer wins for
  metadata, and documents are versioned rather than overwritten.
- **Deletion:** propagates as tombstones (`deleted_at`), then a purge job.
- **Offline:** everything keeps working without the network, and sync queues changes.

Nothing here is needed for the desktop app today. It works fully local and offline.
