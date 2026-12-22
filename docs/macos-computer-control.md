# Computer control on macOS 27.3+ (System & App Protection Override)

## What changed in macOS 27.3

- **Privacy & Security → System & App Protection Override** (TCC service
  `kTCCServiceAccessibility`, URL anchor `Privacy_Accessibility`) is where
  ordinary apps get permission to control other apps. Per requesting app, the
  owner picks target apps and sets each to **Ask First** or **Always**, or
  turns on "Control Your Entire Mac and All Apps".
- **Privacy & Security → Accessibility** (`Privacy_AccessibilityApps`,
  `kTCCServiceAccessibilityApps`) is now only for apps with Apple's
  assistive-technology designation (`com.apple.developer.assistive-technology`:
  screen readers, voice control). Sam is not one and does not claim it.
- An app is listed in System & App Protection Override only after it
  **requests** control. The supported request is
  `AXIsProcessTrustedWithOptions` with `kAXTrustedCheckOptionTargetBundleIdentifier`
  (new in 27.3) plus `kAXTrustedCheckOptionPrompt`. A real accessibility call
  to a running app (for example `AXUIElementCopyAttributeValue`) also
  registers a per-destination request. Requesters appear under
  **+ → Recently Requested**.

## Why Sam could not be added before

Sam called the old untargeted `AXIsProcessTrustedWithOptions(prompt)`, which
on 27.3 registers nothing in the new pane. Its development builds were also
ad-hoc signed inside `~/Documents/.../target/`, so every rebuild was a new
app to macOS (its designated requirement is `cdhash H"…"`).

The system log confirms this
(`/usr/bin/log show --predicate 'subsystem == "com.apple.accessibility.per-app-access"'`):

```
python3.12 … event=request … api=IsProcessTrustedForTargets display=forceShow delivered=ok
universalAccessAuthWarn … event=shipping … phase=notEntitled
universalAccessAuthWarn … event=intake … kind=perDestination … peerResp=<Sam.app pid> result=accepted
universalAccessAuthWarn … event=route … srcMode=denied srcReason=notInTCC result=shippingWarning
TextEdit … decision=denied … hasTeam=0
```

## How Sam registers now

Settings → Access & Permissions → **Computer Control**:

- **Request Access** (owner-pressed only) does two things:
  - Makes the targeted request for Sam's workflow apps only: TextEdit, Finder,
    Safari, Spotify, VS Code and Preview.
  - Makes one harmless read of TextEdit's role attribute, opening TextEdit in
    the background first if needed.
- **Open System Settings** opens System & App Protection Override and also
  makes the targeted request.
- **Retry** asks again.
- **States:** NOT REQUESTED, REQUESTED, PARTIAL, ALLOWED, BLOCKED and
  UNAVAILABLE. BLOCKED means macOS allows control but the owner's "Allow Sam
  to control approved applications" switch in Sam is off.
- **Advanced:** whole-Mac override. It is never the default, and it needs an
  explicit "I understand the risk".
- **Diagnostics** shows:
  - macOS version, bundle id and app path
  - signing (ad hoc or the certificate name)
  - request time
  - whether the targeted API is available, and whether the whole-Mac override is on
  - the TextEdit probe result and Sam's own control switch

Requests are remembered per signing identity. A request made by a different
ad-hoc build does not count.

**A macOS grant never authorizes anything inside Sam.** PermissionEngine,
per-app allowlists, confirmations and HIGH/CRITICAL rules still decide every
action.

## Stable identity for development builds

- `desktop/scripts/sign-dev.sh` uses `SAM_DEV_SIGN_IDENTITY`, or a keychain
  identity named **Sam Development** if one exists. It never creates
  certificates.
- It also stamps `SamDevelopmentBuild=true` into the signed Info.plist.
- `desktop/scripts/install-dev.sh` copies the verified build to
  `/Applications/Sam.app`, or to `~/Applications` with `--user`. Before
  copying, it checks that the build:
  - is a `sign-dev.sh` development build
  - has bundle id `app.sam.desktop`
  - passes `codesign --verify --strict`
- The installer refuses to replace a Sam.app that isn't a development build,
  or one that is running. After copying, it checks that the cdhash and the
  files are identical to the build.

With a stable certificate, the designated requirement becomes
`identifier "app.sam.desktop" and certificate leaf = H"…"`. That stays the
same across rebuilds, so grants are kept. With ad-hoc signing they are not.

If an old grant ever blocks a new stable build, reset only Sam's entry, after
checking the bundle id:

```
tccutil reset Accessibility app.sam.desktop
```

Never use `tccutil reset All`.
