# CDI — Control & Decision Interface

CDI is Sam's trusted pipeline between what the owner says and what happens
on the Mac. Models only **propose**; CDI decides whether and how an action
may run, and PermissionEngine is the only authority.

```
voice / text
  → DecisionRouter        (src/sam/cdi/router.py — deterministic intents;
                            model proposals only for "which app", validated)
  → CapabilityRegistry    (src/sam/cdi/registry.py — is it really available now?)
  → PermissionEngine      (APPLICATION / COMPUTER grants from owner config only)
  → ActionExecutor        (src/sam/cdi/mac.py, spotify.py — bounded primitives,
                            fixed scripts, no shell)
  → ResultVerifier        (structured status; focus re-checked after input)
  → ActionHistory         (one grouped Activity entry: "Spotify: Paused playback")
  → brief reply           ("Paused.")
```

## Statuses

Every action returns `success`, `failed`, `denied`, `confirm_required` or
`not_available`, plus a reason code. Only `{action, status, reason}` is ever
fed back; no screen content or typed text.

## Capabilities (runtime availability)

| Capability | Needs |
|---|---|
| `app.open`, `folder.open`, `file.open`, `browser.navigate` | owner-allowed app / approved places |
| `spotify.playback` (play, pause, next, previous, what's playing) | Spotify allowed + macOS Automation (asked once) |
| `spotify.play_specific` ("Play Pink Floyd", "Search for Interstellar soundtrack") | Spotify allowed + Accessibility (no Web API, no OAuth) |
| `mouse.scroll`, `mouse.click` | in-app control ON + Accessibility; click uses the app's Accessibility tree first, the local vision model (Screen Recording) only as backup |
| `keyboard.type`, `keyboard.shortcut` | in-app control ON + Accessibility; **always confirmed** (HIGH) |
| `window.move` (center, edges, halves, bigger/smaller, fill, size WxH) | in-app control ON + Accessibility; frame clamped to the window's display and **read back** to verify |
| `view.zoom` (zoom in / out) | in-app control ON + Accessibility; fixed `cmd+=` / `cmd+-` |
| `local_image.generate` (= `LOCAL_IMAGE_GENERATION`) | Local Creative Mode ON + the pinned on-device model installed (see `docs/local-image.md`) |
| `local_image.open` ("Open it in Preview") | Preview allowed; opens Sam's latest generated image |

Before each model turn the agent receives `CdiRouter.manifest()`: allowed
apps and their state, approved place names, available and unavailable
capabilities with reasons. No credentials, paths or secrets.

## Device agent loop

`OBSERVE → PLAN → PERMISSION CHECK → ACT → OBSERVE`, ending in SUCCESS,
FAILURE, CONFIRMATION REQUIRED or BLOCKED.

- **Plan** (`sam/cdi/tasks.py`): deterministic. "Open Spotify, search for Pink
  Floyd and play something" splits at command boundaries only (", and then",
  ", then", " and " before a verb) into at most 6 steps; every step must parse,
  or the sentence isn't treated as a task. No model output becomes a step.
- **Permission check**: each step goes through the PermissionEngine on its
  own. A step that needs approval pauses the task; approving it resumes from
  that step (the approval is bound to that one step).
- **Observe** (`sam/cdi/ax.py`): the allowed app's Accessibility tree, read
  for one pid, bounded (1500 nodes, depth 40), never persisted. Password
  fields (`AXSecureTextField`) are never typed into or matched for clicks.
- **Verify** (#37, no false success): "Opened" = the app is running within 8
  s; "Played" = the player reports `playing` with a new track; "Clicked" = the
  window's Accessibility signature changed; "Typed" = the text appears in the
  focused field. Otherwise the reply says what didn't happen.

### Spotify search and play

API → Apple Events → bounded UI automation. Without a Web API, Sam opens
`spotify:search:<url-encoded query>` (only that scheme, only for
`com.spotify.client`), waits for the results, presses the first "Play …"
button found by Accessibility, then verifies playback with the fixed
`now_playing` script. Failures are reported plainly ("I couldn't find
something to play for …") and recorded as a self-improvement signal.

## Owner controls (Settings → Access & Permissions → Applications)

- Per app: ALLOWED / ASK EVERY TIME / BLOCKED (UNAVAILABLE when uninstalled).
  Only the choices that would change something are shown, plus **Test**:
  a read-only check that returns "Working." or the exact missing requirement
  (blocked, not installed, which macOS permission). Test never opens,
  clicks or types.
- Control level: **Private** (open allowed apps only) / **Balanced**
  (in-app control, every step asks) / **Power User** (routine clicks and
  scrolls don't ask). These map to the two trusted settings below.
- Folders Sam can open: Add Folder / Remove / Revoke All. Removing a default
  (Desktop, Documents, Downloads) is remembered.
- Every change rebuilds the grants immediately (no restart).
- **Let Sam control allowed apps** (`apps.control`, default off): creates
  COMPUTER grants scoped per app — `screen/<bundle>`, `mouse/<bundle>`,
  `window/<bundle>`, `keyboard/<bundle>` — only for allowed /
  confirm-each-time apps.
- **Power User mode** (`apps.power_user`): scroll/click in allowed apps run
  without the extra question. Typing, shortcuts (HIGH), sending, deleting,
  payments, account changes and credentials still require approval.

## Safety properties

- Input actions target the front-most non-Sam app; if it isn't owner-allowed
  the action is denied before anything is captured or posted.
- Screen understanding: one capture of that app's window, held in memory,
  sent only to the local Ollama vision model on 127.0.0.1; the proposed point
  must lie inside the window. Never continuous, never persisted.
- Confirmations are single use and bound to the exact step (`"TextEdit: type:
  sha256:…"`, `"Spotify: Paused playback"`).
- Shortcuts that quit apps, close windows or delete (`cmd+q`, `cmd+w`,
  `cmd+delete`) are out of scope.
- Spotify uses fixed AppleScript strings only; no model text enters a script.
  **Success is verified**: play → the player reports `playing`, pause →
  `paused`, next/previous → a different track id (or the same track
  restarted). Exit code 0 without a state change is `failed / not_verified`.
- Window control acts only on the focused window of the allowed front app
  (never Sam: Sam is excluded as a target and its own pids are refused); the
  new frame is computed from a fixed vocabulary, clamped on screen, applied
  through Accessibility and read back.
- Deterministic intents (playback, scroll, type, click, window, zoom, open)
  never consult a model, so they work in OFFLINE ONLY with zero cloud calls.

## macOS permissions and signing

Sam.app's sidecar is attributed to Sam.app. Mouse/keyboard/windows need
Accessibility, window capture needs Screen Recording, Spotify control needs
Automation (prompted on first use; `NSAppleEventsUsageDescription` is in
`Info.plist`). Settings → Applications shows each state (ALLOWED / REQUIRED /
NOT ASKED YET) and re-checks on focus and every few seconds while one is
missing; Automation is read with `AEDeterminePermissionToAutomateTarget`
(never prompting). Whether grants survive a rebuild depends on signing: see
`docs/signing.md`.
