#!/usr/bin/env bash
# Production desktop artifact (Phase 17): the trusted backend + the Tauri app.
#   1. build-backend.sh -> $SAM_BACKEND_DIST/python (outside the repository)
#   2. tauri build (app bundle, not signed with any owner identity) with that
#      directory bundled as Contents/Resources/backend/python
#
#   --dev-voice-test-mode   DEVELOPMENT ONLY: compile the shell with
#                           SAM_DEV_VOICE_IDENTITY_BYPASS=1 (owner speaker
#                           check bypassed for ordinary voice turns; shown in
#                           Settings as "Development voice identity bypass
#                           enabled"). Never distribute such a build.
set -euo pipefail
# The bypass is compiled in ONLY by the explicit flag, never inherited.
unset SAM_DEV_VOICE_IDENTITY_BYPASS
for arg in "$@"; do
  case "$arg" in
    --dev-voice-test-mode) export SAM_DEV_VOICE_IDENTITY_BYPASS=1 ;;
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
