#!/usr/bin/env bash
# Production desktop artifact (Phase 17): the trusted backend + the Tauri app.
#   1. build-backend.sh -> $SAM_BACKEND_DIST/python (outside the repository)
#   2. tauri build (app bundle) with that directory bundled as
#      Contents/Resources/backend/python
#   3. sign-dev.sh: SAM_DEV_SIGN_IDENTITY (an identity already in the owner's
#      keychain) or ad hoc. Never notarized or published.
#
#   --dev-voice-test-mode   DEVELOPMENT ONLY: compile the shell with
#                           SAM_DEV_VOICE_IDENTITY_BYPASS=1 (owner speaker
#                           check bypassed for ordinary voice turns; shown in
#                           Settings as "Development voice identity bypass
#                           enabled"). Never distribute such a build.
#   --dev-self-improvement  DEVELOPMENT ONLY: compile this checkout's path in
#                           (SAM_DEV_SELF_IMPROVEMENT_REPO) so Sam can run its
#                           bounded, owner-approved self-improvement loop on
#                           it. Never distribute such a build.
#   --dev-self-improvement=/abs/checkout  the same, for a separate checkout.
set -euo pipefail
# Dev-only switches are compiled in ONLY by explicit flags, never inherited.
unset SAM_DEV_VOICE_IDENTITY_BYPASS SAM_DEV_SELF_IMPROVEMENT_REPO
for arg in "$@"; do
  case "$arg" in
    --dev-voice-test-mode) export SAM_DEV_VOICE_IDENTITY_BYPASS=1 ;;
    --dev-self-improvement)
      SAM_DEV_SELF_IMPROVEMENT_REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
      export SAM_DEV_SELF_IMPROVEMENT_REPO ;;
    --dev-self-improvement=/*)
      # A separate development checkout (e.g. outside TCC-protected folders
      # such as ~/Documents, so Sam never waits on a folder-access prompt).
      SAM_DEV_SELF_IMPROVEMENT_REPO="${arg#--dev-self-improvement=}"
      [ -d "$SAM_DEV_SELF_IMPROVEMENT_REPO/.git" ] || { echo "not a git checkout: $SAM_DEV_SELF_IMPROVEMENT_REPO" >&2; exit 2; }
      export SAM_DEV_SELF_IMPROVEMENT_REPO ;;
    *) echo "unknown option: $arg" >&2; exit 2 ;;
  esac
done
if [ "${SAM_DEV_VOICE_IDENTITY_BYPASS:-}" = "1" ]; then
  echo "WARNING: building with Development Voice Test Mode (owner voice identity bypass)." >&2
fi
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
export SAM_BACKEND_DIST="${SAM_BACKEND_DIST:-$HOME/Library/Caches/app.sam.desktop.build/backend-dist}"
"$HERE/build-backend.sh"
CONFIG="$(printf '{"bundle":{"resources":{"%s/python/":"backend/python/"}}}' "$SAM_BACKEND_DIST")"
cd "$ROOT/desktop"
npx tauri build --bundles app --config "$CONFIG"
# Development signing: a stable identity (SAM_DEV_SIGN_IDENTITY) keeps the
# owner's macOS permissions across rebuilds; otherwise sealed ad hoc.
"$HERE/sign-dev.sh" "$ROOT/desktop/src-tauri/target/release/bundle/macos/Sam.app"
