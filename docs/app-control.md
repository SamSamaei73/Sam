# Mac app control (owner-approved)

Sam can open Mac apps, folders, files and web pages **only for apps the owner
has allowed**. Every action goes through the PermissionEngine.

```
owner's words (voice or chat)
  → AppCommandRouter: deterministic parse ("open VS Code", "فایندر رو باز کن")
      └─ if unresolved: local model PROPOSES one tool call (data only;
         enums = the owner's allowed apps and places)
  → validation (discovered app, owner-named place, top-level file, http(s) URL)
  → PermissionEngine: APPLICATION / EXECUTE / applications/<bundle id>
  → MacLauncher: /usr/bin/open -b <bundle id> [target]   (no shell)
```

## Owner controls

Settings → Access & Permissions → **Applications**:

| State | Meaning |
|---|---|
| ALLOWED | Sam may open it. It never asks again. |
| CONFIRM REQUIRED | Each open shows the standard confirmation dialog. The owner answers it with a click; a voice can never satisfy a confirmation. |
| NOT ALLOWED | Sam refuses and says where to allow it. |
| UNAVAILABLE | The owner made a decision for an app that is no longer installed. |

- **APPLICATION grants come from these decisions only.** They are tagged
  `origin=app_access` and rebuilt on every change. The LLM, the frontend and
  tool output cannot create them.
- **Places** are named folders Sam may open. The defaults are Desktop,
  Documents and Downloads, and the owner can add more, such as "Sam project".
  A place must be an existing folder inside the home folder, not hidden and
  not in `~/Library`.
- **Files** are opened by exact name, and only at the top level of a place.
  There is no recursion, no hidden files and no path separators. Only
  **document types** are opened (PDF, text, Office/iWork, images,
  audio/video). Scripts, apps, installers, disk images, shortcuts and link
  files are never handed to an app, because Finder would *run* them.
- **Power User preset** sets *launch* access only, for Finder, Safari,
  Chrome, VS Code, Preview, Notes, TextEdit and Calendar. Terminal is set to
  confirm. The preset can't touch other permissions: sending, deleting,
  payments, account or security changes, credentials, Career SUBMIT/SEND and
  HIGH/CRITICAL actions are separate resources that still always need
  confirmation.

## macOS permissions

| Permission | Status shown | Why |
|---|---|---|
| Accessibility | granted / required | Only needed to click and type inside apps. Opening apps doesn't need it. |
| Screen Recording | granted / required | Only for a single screenshot the owner asks for. Sam never records the screen. |
| Automation | asked on first use | macOS asks per app. |
| Full Disk Access | not requested | Sam doesn't need it. |

"Open System Settings" opens the matching privacy pane. Sam never changes
macOS settings itself.

## Discovery

The catalog reads the top level of `/Applications`, `/Applications/Utilities`,
`/System/Applications` (and its Utilities folder) and `~/Applications`. It
reads `Info.plist` only and never scans recursively. A symlinked bundle counts
only if it resolves into the sealed `/System` volume; macOS ships Safari this
way. Apps are shown by their file name, as Finder shows them.

## Security

- A named file or folder that isn't an approved place, or a document at the
  top of one, gets "I couldn't find that file or folder in your approved
  places." Sam never opens the app without it and never asks the model to
  guess a path.
- App proposals come from a tool-reliable local model (qwen3.5:4b or 9b),
  never the FAST chat model.
- Local model output never executes anything. A proposal must name an
  allowed app, an owner place or an http(s) URL. Anything else, including an
  unknown tool or several calls, is dropped.
- There's no shell, no AppleScript and no arbitrary arguments. The launcher's
  argv is fixed: `/usr/bin/open -b <validated bundle id> [validated target]`.
- `javascript:`, `file:` and relative targets are rejected. A file name like
  "notes.pdf" is never turned into a URL.
- Guests never reach the app router, because the guest agent is separate.
- Confirmations are single use and expire. A retry before the owner decides
  is denied.

## Tests

`tests/test_app_control.py` (discovery, grants, parsing in English and
Persian, places, files, the URL guard, model proposals, confirmations, the
agent wrapper), `tests/test_local_ai.py` (the tool-proposal enums) and
`desktop/src/test/applications.test.tsx` (the Settings UI, the preset, the
chat confirmation dialog).
