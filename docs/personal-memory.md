# Personal Life Memory

Sam's long-term, owner-controlled model of the owner. It's local, provider-independent and separate from raw History.

## Pipeline

```
owner message → extract (EN/FA, deterministic) → classify (domain, kind, time)
  → salience (importance, confidence) → privacy policy (fail closed)
  → dedup / update / supersede → SQLite (+ evidence, links)
```

* The extractor sees **only the owner's own words**. It never sees Sam's reply, Knowledge passages, web pages or tool output, so retrieved content cannot rewrite owner preferences.
* Nothing is learned during a **Temporary conversation**.
* Questions ("Who was helping me…?") never become memories.

## Model (`sam.lifememory.models`, migration V10)

| Field | Values |
|---|---|
| domain | preference, personal_context, life_event, relationship, goal, project, work, reflection, routine, decision |
| kind (fact vs inference) | owner_stated_fact, owner_preference, observed_pattern, sam_inference, life_event, decision, manual_owner_entry |
| layer | episodic, semantic, project, personal (working memory stays per-conversation) |
| temporal | current, historical, temporary (with `valid_until`), superseded (`superseded_by`) |
| importance | high (explicit request, decision, correction), medium, low |
| status | active, candidate (weak evidence, never sent to a model), archived |
| provenance | `life_memory_evidence` (date, source, ≤240-char excerpt of the owner's words; 20 newest) |
| graph | `life_memory_links` (person → helps_with → project, memory → about_project → project) |

Closed vocabularies are SQL `CHECK`s. Writes are upserts, never `REPLACE`, because a REPLACE would cascade-delete evidence. Deleting a memory cascades to its evidence and links, with `secure_delete` on.

## Learning

* **Explicit:** "remember that…", "don't forget…", "keep in mind…", "from now on…", "always…/never…", and the Persian equivalents "یادت باشه…", "از این به بعد…". These are stored HIGH with confidence 1.0.
* **Corrections:** "don't ask me routine questions", "this is how I want it". These become HIGH workflow preferences.
* **Passive:** stated preferences, relationships, events, goals, decisions, routines and work, at MEDIUM.
* **Patterns:** a style signal ("be concise", "too long") is an `observed_pattern` *candidate*. It is used only after **3** signals; confidence rises with evidence.
* **Feelings:** stored as dated, **temporary** reflection context in the owner's words, never as a trait. Health or diagnostic labels are never learned passively, and Sam's own inferences may not carry them at all.

## Consolidation (`LifeMemoryEngine.consolidate`)

Runs at startup, every 25 observed turns, and on "Tidy up now". It:

* merges exact duplicates, moving evidence and links;
* expires temporary context (it becomes historical);
* promotes patterns with ≥3 signals;
* forgets weak candidates older than 120 days;
* archives low-importance items older than 180 days;
* demotes medium-importance items older than 365 days;
* supersedes older current memories on the same subject (for example `voice:any`, `style:length`, `workflow:routine_questions:<project>`).

Pinned and explicitly requested memories are never decayed.

## Retrieval and personalization

`PersonalizationContextBuilder` builds a block for each turn:

* **Contents:** confirmed standing style and workflow preferences in scope (≤6), plus up to 6 relevant memories, ranked by relevance (token overlap plus domain cues), scope, importance, recency, confidence and pin/explicit status.
* **Isolation:** another project's memories never appear.
* **Size:** capped at 2,400 characters.
* **Framing:** each line is labelled by kind ("You told Sam", "Pattern Sam noticed", "Sam's inference (not a fact)"). The block states that it grants no permission.
* **Sensitive context:** personal memories are included only when relevant, and raise the request's privacy class to PERSONAL.

The same block goes to Claude, a local model, or nowhere (deterministic paths). Memory belongs to Sam, so switching models changes nothing.

## Owner control

* **Chat (trusted code, before any model; works with no model):**
  * "What do you remember about me?"
  * "What do you know about my Sam project?"
  * "Why do you think I prefer…?" (answered with provenance)
  * "Forget that…" (deletes the single clear match; ambiguous matches are listed instead)
  * "Off the record" / "don't remember this conversation" turns Temporary conversation on.
* **Settings → Memory & Personalization:**
  * Tabs: Overview (owner context summary, derived and not stored), Preferences, Personal context, Life events, Projects, Goals, Decisions, Relationships, Routines, Archived/Superseded.
  * Actions: search, edit/correct (the kind becomes `manual_owner_entry`), pin, change scope, mark outdated, restore, delete (two-step), add, tidy up, delete all (explicit confirmation).
  * Toggles: **Personal Reflection Memory** (default OFF), **Temporary conversation**, and whether temporary conversations use existing memory.

## Privacy and security

* **Secrets:** passwords, API keys, tokens, one-time codes, private keys and card/bank numbers are refused by the policy *and again* by the store, and never stored, even on explicit request. Evidence excerpts with secrets are dropped.
* **Storage:** local SQLite in the app database. History and audit entries are content-free ("Memory saved"). Memory content is shown only in the owner's own UI.
* **Access:** the model has no memory route or handle. Routes require the owner bridge token and accept closed inputs only.
* **Backups:** the whole database is backed up, so memories, evidence, links and settings are included. Restore validation loads Personal Life Memory before swapping. Credentials stay in the Keychain.

## Measured (tests)

* Write latency: < 25 ms per memory.
* Retrieval: < 250 ms over 1,500 memories in tests.
* Context: ≤ 2,400 characters.
