# Development signing and macOS permissions (TCC)

## Current identity (before this change)

`tauri build` produced a **linker-signed, ad-hoc** binary: `Identifier=sam_desktop`,
`Signature=adhoc`, `Info.plist=not bound`, no sealed resources, no Team ID.
`security find-identity -p codesigning` on the development Mac shows
**0 identities**.

## TCC impact

macOS stores each privacy grant (Accessibility, Screen Recording, Automation)
against the app's *designated requirement*. Ad-hoc code has no certificate, so
its requirement is its **code hash (cdhash)**, which changes on every build.
Every rebuild therefore looks like a new app and the owner must grant again.

## Proposed stable identity

`desktop/scripts/sign-dev.sh` (run by `build-release.sh` after `tauri build`):

* `SAM_DEV_SIGN_IDENTITY="<name>"` set and present in the owner's keychain →
  signs the bundled Python runtime, then the bundle, with identifier
  `app.sam.desktop`. Designated requirement:
  `identifier "app.sam.desktop" and certificate leaf = H"<cert hash>"`, the
  same on every rebuild, so **grants are kept**.
* Not set → the bundle is sealed **ad hoc** with the stable identifier
  `app.sam.desktop` (Info.plist bound, resources sealed). Grants still reset
  per build (no certificate).

Options, in order of preference:

1. **Developer ID Application / Apple Development** certificate (an Apple
   developer account). Best; also the path to notarized releases later.
2. **Self-signed "Sam Development" code-signing certificate** made in Keychain
   Access (Certificate Assistant → Create a Certificate → Self Signed Root,
   Code Signing). Free, local to this Mac, fine for internal development;
   not valid for distribution.

The script never creates, imports or trusts a certificate, never notarizes
and never publishes.

## What still changes between builds

* The code hash (always; harmless once a certificate anchors the requirement).
* With ad-hoc sealing only: every TCC grant.
* Grants are also lost if the identity is replaced or the bundle identifier
  changes. Moving the app is fine.
