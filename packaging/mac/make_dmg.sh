#!/usr/bin/env bash
# Pack the app into a dmg with an Applications shortcut to drag it onto.
#   packaging/mac/make_dmg.sh dist/DouyinThaiSubtitles.app dist/DouyinThaiSubtitles-mac.dmg
set -euo pipefail
app="$1"
out="$2"
staging="$(mktemp -d)"
trap 'rm -rf "$staging"' EXIT
ditto "$app" "$staging/$(basename "$app")"
ln -s /Applications "$staging/Applications"
rm -f "$out"
hdiutil create -volname "Douyin Thai Studio" -srcfolder "$staging" -ov -format UDZO "$out"
