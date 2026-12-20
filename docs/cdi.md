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
| `spotify.play_specific` | Spotify Web API (OAuth) — **not configured**; reported honestly |
| `mouse.scroll`, `mouse.click` | in-app control ON + Accessibility; click also Screen Recording + local vision model |
| `keyboard.type`, `keyboard.shortcut` | in-app control ON + Accessibility; **always confirmed** (HIGH) |
| `window.move` | not supported yet |

Before each model turn the agent receives `CdiRouter.manifest()`: allowed
apps and their state, approved place names, available and unavailable
capabilities with reasons. No credentials, paths or secrets.

## Owner controls (Settings → Access & Permissions → Applications)

- Per app: Allowed / Confirm each time / Denied.
- **Let Sam control allowed apps** (`apps.control`, default off): creates
  COMPUTER grants scoped per app — `screen/<bundle>`, `mouse/<bundle>`,
  `keyboard/<bundle>` — only for allowed / confirm-each-time apps.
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

## macOS permissions and ad-hoc signing

Sam.app's sidecar is attributed to Sam.app. Mouse/keyboard need
Accessibility, window capture needs Screen Recording, Spotify control needs
Automation (prompted on first use; `NSAppleEventsUsageDescription` is in
`Info.plist`). Development builds are **ad-hoc signed**, so macOS ties these
grants to each build's code hash: after a rebuild they must be granted again.
A stable Developer ID signature removes that.
