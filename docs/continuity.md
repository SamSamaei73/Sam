# Conversation continuity

New Chat starts a new **thread**, not a new Sam. Sleep, restart and New Chat
keep what matters; nothing is dumped wholesale into a prompt.

## What is kept (local SQLite, schema V11)

- `conversation_threads`: id (32 hex), title, timestamps. At most 500.
- `conversation_turns`: owner / Sam turns per thread (text or voice), capped
  at 400 per thread. Secret-like text is replaced with "(not saved)".
- `conversation_checkpoints`: one per thread, rebuilt after every turn and at
  sleep / New Chat: what was discussed, open items, Sam's follow-ups.
  Deterministic (no model call). Feelings appear only when Personal
  Reflection Memory is on; secrets never.

Temporary conversations store nothing.

## What each turn receives (`ContinuityContextBuilder`)

One bounded block (≤ 7000 chars), a single context part:

1. Response style (trusted runtime setting `response.style`, default
   `concise`; "explain", "why", "full report", "teach me" ask for detail on
   that turn only).
2. Earlier turns of the current thread (up to 6 pairs; also passed as real
   history to the agent).
3. "Recent conversations": up to 3 checkpoints from the last 30 days, ranked
   by relevance and recency; the most recent thread (≤ 7 days) is always
   included, so "what were we fixing?" works after New Chat.
4. Active project, when known.
5. The few relevant owner memories (Personal Life Memory).

History (Settings → History) is the raw record; continuity is what is
retrieved. Deleting a thread removes its turns and checkpoint.

## Routes

`POST /desktop/v1/conversations` (owner only, closed): `list`, `get`, `new`
(checkpoints the previous thread), `clear`, `delete`, `style`.

Tests: `tests/test_continuity.py`.
