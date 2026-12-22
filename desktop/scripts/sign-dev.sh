#!/usr/bin/env bash
# Sign a locally built Sam.app for DEVELOPMENT on this Mac (never notarized,
# never published).
#
#   SAM_DEV_SIGN_IDENTITY="Sam Development"  desktop/scripts/sign-dev.sh <Sam.app>
#
# With SAM_DEV_SIGN_IDENTITY set (a code-signing identity already in the
# owner's keychain: an Apple Development / Developer ID certificate, or a
# self-signed "Code Signing" certificate made in Keychain Access), the app's
# designated requirement becomes
#     identifier "app.sam.desktop" and certificate leaf = H"<cert hash>"
# which stays the same on every rebuild, so macOS keeps the owner's
# Accessibility / Screen Recording / Automation grants.
#
# Without it the bundle is sealed ad hoc with the stable identifier
# app.sam.desktop. Ad-hoc code has no certificate, so macOS ties grants to
# the code hash, which changes with every build: grants must be given again.
#
# This script never creates, imports or trusts a certificate; it only uses
# one the owner already has.
set -euo pipefail
APP="${1:?usage: sign-dev.sh <path/to/Sam.app>}"
[ -d "$APP/Contents/MacOS" ] || { echo "not an app bundle: $APP" >&2; exit 2; }
ID="${SAM_DEV_SIGN_IDENTITY:-}"
# Default: the owner's "Sam Development" certificate, if one exists, so every
# development build has the same designated requirement without extra flags.
if [ -z "$ID" ] && /usr/bin/security find-identity -p codesigning | grep -Fq '"Sam Development"'; then
  ID="Sam Development"
fi
if [ -n "$ID" ]; then
  if ! /usr/bin/security find-identity -p codesigning | grep -Fq "\"$ID\""; then
    echo "signing identity not found in the keychain: $ID" >&2
    exit 3
  fi
  SIGN=("$ID")
  echo "Signing Sam.app with the development identity \"$ID\" (stable across rebuilds)." >&2
else
  SIGN=("-")
  echo "No SAM_DEV_SIGN_IDENTITY: sealing Sam.app ad hoc (macOS permissions reset on each rebuild)." >&2
fi
# Mark this as a DEVELOPMENT build (sealed by the signature below), so
# install-dev.sh only ever replaces a development install.
/usr/libexec/PlistBuddy -c "Delete :SamDevelopmentBuild" "$APP/Contents/Info.plist" 2>/dev/null || true
/usr/libexec/PlistBuddy -c "Add :SamDevelopmentBuild bool true" "$APP/Contents/Info.plist"
/usr/bin/xattr -cr "$APP"  # codesign refuses extended attributes ("detritus")
# Inner code first (the bundled Python runtime), then the bundle itself.
while IFS= read -r -d '' file; do
  if /usr/bin/file -b "$file" | grep -q "Mach-O"; then
    /usr/bin/codesign --force --sign "${SIGN[0]}" --timestamp=none "$file"
  fi
done < <(find "$APP/Contents/Resources" -type f \( -perm -u+x -o -name "*.so" -o -name "*.dylib" \) -print0)
# A file-provider folder (e.g. iCloud Desktop & Documents) can put Finder info
# back on the bundle root: clear it again right before sealing.
/usr/bin/xattr -c "$APP"
/usr/bin/codesign --force --sign "${SIGN[0]}" --timestamp=none \
  --identifier app.sam.desktop "$APP"
/usr/bin/codesign --verify --strict "$APP"
/usr/bin/codesign -d -r- "$APP" 2>&1 | sed -n 's/^designated => /designated requirement: /p' >&2
