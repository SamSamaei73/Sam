# Language lock: English and Persian only, by default

Sam converses in English and Persian. It never switches into another language
on its own. This rule is enforced in trusted runtime code
(`src/sam/language/lock.py` and `src/sam/language/policy.py`), not just in a
prompt. Language is presentation only: it never changes a permission, a
confirmation, a principal or a scope.

## Root cause of the "Persian conversation switched to Turkish" bug

1. **Whisper picked Turkish.** Local Whisper (faster-whisper `small`) chose the
   decode language by itself, from all 99 languages. On a short or noisy clip
   the detector is unreliable. The clip was "heard" as Turkish, so it was
   decoded as Turkish text in Latin script.
2. **The policy adopted it.** The recognizer's language tag became the
   response language as-is (`LanguagePolicy.resolve`: `heard =
   stt_tag or script`). The model was then told to "Respond in Turkish".
3. **The voice followed.** The Turkish reply went to speech. Nothing in the
   chain remembered that the conversation was Persian.

## What happens now

| Layer | Rule |
|---|---|
| Speech recognition | Detection may only pick an **allowed** language (`en`, `fa`, plus an explicit temporary one). A winner with under 80% of the allowed probability mass never replaces the current conversation language. A Turkish-sounding clip is decoded as Persian or English, never as Turkish. Applies to the conversation and wake recognizers (`LocalWhisperTranscriptionProvider.language_chooser`) |
| Response language | Sticky per conversation. Fallback order: current conversation language, then the previous valid owner turn, then script evidence (Persian or Arabic script gives `fa`, Latin gives `en`), then the owner's default. Fewer than 3 words never switch on their own (wake words, "OK", names, noise). Persian with English technical words counts as Persian. Arabic-script text counts as Persian |
| Model request | Every system instruction states the policy and the active language, and says documents, tools and Knowledge must not change the answer language. `ModelRequest.allowed_languages` carries the allowed set |
| Model output | Chat: a reply written in another language is regenerated once on the same route (a language slip is not a refusal). If it still slips, the reply is refused as `language_not_allowed`. Voice: the text stays on screen, but it is never spoken |
| Speech output | `SamSpeechService.queue` refuses any text written in a language that is not active (`language_not_allowed`). This covers streamed phrases, full replies, previews and greetings |
| Wake acknowledgement | Only "Hi, I'm listening." or "سلام، گوش می‌دم." |

## Explicit extra language

- **Turning it on:** an explicit owner request enables one temporary language
  for the current conversation only. Examples: "Use Turkish for this
  conversation", "speak French", "به ترکی حرف بزن".
- **Not a request:** mentioning a language ("Turkish coffee") is not a request.
- **Visibility:** Settings → Language shows the temporary language while it is
  active.
- **Turning it off:** it ends when the conversation ends, when the owner asks
  for English or Persian again, or when the owner turns the option off. It is
  never saved.
- **Who can use it:** guests can never enable one.
- **Speech:** Sam has no voice for most extra languages, so these replies are
  shown as text.

## Settings → Language

- **Languages:** English ✓ and Persian ✓. Other languages are shown off and
  cannot be enabled.
- **Start conversations in:** Auto (English or Persian), English, or Persian.
  Stored as the owner choice `language.default`.
- **Allow a temporary extra language when I explicitly ask:** default on.
  Stored as `language.allow_temporary`.

Both choices are closed values in `storage/settings.py`, added by migration V7.
They are changed only through the owner-bound routes `POST
/desktop/v1/language` and `/language/set`, via the Tauri commands
`sam_language_settings` and `sam_language_set`.

## Tests

`tests/test_language_lock.py` covers:

- **The Turkish regression,** at unit level and end to end.
- **Stickiness:** English and Persian conversations stay sticky; short commands
  and wake words never switch.
- **Language rules:** code-switching counts as Persian; Persian is preferred
  over Arabic.
- **Recognition:** the fallback order, and the low-confidence recognizer rule.
- **Explicit requests:** detection; ending the temporary language; the owner's
  off switch; the guest restriction.
- **Content:** documents and tools cannot change the answer language.
- **Output:** the speech guard, chat regeneration, the wake greeting.
- **Settings:** the settings routes.

The frontend tests are in `desktop/src/test/language-lock.test.tsx`.
