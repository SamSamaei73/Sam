#!/usr/bin/env bash
# Install the exact Sam.app that was just built and tested into a STABLE
# location, so macOS privacy grants (System & App Protection Override,
# Screen Recording, Automation) attach to one path + one signing identity.
#
#   desktop/scripts/install-dev.sh [--user]
#
# Destination: /Applications/Sam.app (or ~/Applications/Sam.app with --user,
# or when /Applications isn't writable). It refuses to overwrite a Sam.app
# that this script didn't install (no development marker): a production or
# other build is never silently replaced. Sam must not be running there.
# Afterwards the installed copy is verified byte-identical to the build.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC="$HERE/../src-tauri/target/release/bundle/macos/Sam.app"
BUNDLE_ID="app.sam.desktop"

DEST_DIR="/Applications"
if [ "${1:-}" = "--user" ] || [ ! -w "$DEST_DIR" ]; then
  DEST_DIR="$HOME/Applications"
  mkdir -p "$DEST_DIR"
fi
DEST="$DEST_DIR/Sam.app"

[ -d "$SRC/Contents/MacOS" ] || { echo "no built Sam.app at $SRC (run build-release.sh first)" >&2; exit 2; }
id_of() { /usr/libexec/PlistBuddy -c "Print CFBundleIdentifier" "$1/Contents/Info.plist" 2>/dev/null || true; }
dev_of() { /usr/libexec/PlistBuddy -c "Print SamDevelopmentBuild" "$1/Contents/Info.plist" 2>/dev/null || true; }
[ "$(dev_of "$SRC")" = "true" ] || { echo "built Sam.app isn't a sign-dev.sh development build" >&2; exit 2; }
[ "$(id_of "$SRC")" = "$BUNDLE_ID" ] || { echo "built bundle id is not $BUNDLE_ID" >&2; exit 2; }
/usr/bin/codesign --verify --strict "$SRC" || { echo "built Sam.app fails signature verification" >&2; exit 2; }

if [ -e "$DEST" ]; then
  if [ "$(id_of "$DEST")" != "$BUNDLE_ID" ] || [ "$(dev_of "$DEST")" != "true" ]; then
    echo "refusing: $DEST exists and is not a Sam development build. Move it away yourself." >&2
    exit 3
  fi
  if pgrep -f "$DEST/Contents/MacOS/sam-desktop" >/dev/null; then
    echo "refusing: Sam is running from $DEST. Quit it first." >&2
    exit 4
  fi
fi

# Stage next to the destination, then swap (never a half-copied bundle).
STAGE="$(mktemp -d "$DEST_DIR/.Sam.install.XXXXXX")"
trap 'rm -rf "$STAGE"' EXIT
/usr/bin/ditto "$SRC" "$STAGE/Sam.app"
if [ -e "$DEST" ]; then
  mv "$DEST" "$STAGE/Sam.previous.app"
fi
mv "$STAGE/Sam.app" "$DEST"
rm -rf "$STAGE/Sam.previous.app"

# Verify: same signature (cdhash), same bytes.
cdhash() { /usr/bin/codesign -dvvv "$1" 2>&1 | sed -n 's/^CDHash=//p'; }
[ "$(cdhash "$SRC")" = "$(cdhash "$DEST")" ] || { echo "installed cdhash differs from the build" >&2; exit 5; }
diff -rq "$SRC" "$DEST" >/dev/null || { echo "installed files differ from the build" >&2; exit 5; }
/usr/bin/codesign --verify --strict "$DEST"
echo "Installed $(cdhash "$DEST" | cut -c1-12) to $DEST"
/usr/bin/codesign -dvv "$DEST" 2>&1 | grep -E "^(Signature|Authority)=" | head -2 >&2
