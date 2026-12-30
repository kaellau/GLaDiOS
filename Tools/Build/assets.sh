#!/bin/bash
set -euo pipefail
umask 077
root=$(cd "$(dirname "$0")/../.." && pwd)
work=${IDECK_WORK:-"$root/../work/bcd/r18"}
catalog="$work/native/app/Madeira/Assets.xcassets"
if [[ $# -gt 0 ]]; then
  [[ $# == 2 && $1 == --catalog-only ]] || { echo "Usage: assets.sh [--catalog-only Assets.xcassets]" >&2; exit 2; }
  catalog="$2"
fi
document="$root/Assets/AppIcon.icon"
ictool="${DEVELOPER_DIR:-$(xcode-select -p)}/../Applications/Icon Composer.app/Contents/Executables/ictool"
scratch=$(mktemp -d)
trap 'rm -rf "$scratch"' EXIT
design=(--design-generation 27)
if [[ $(xcrun --sdk iphoneos --show-sdk-version) == 26.* ]]; then
  # Icon Composer 26 has only one design generation.
  design=()
fi
render_gladios_mark() {
  "$ictool" "$document" --export-image --output-file "$2" --platform iOS \
    --rendition Default --width "$1" --height "$1" --scale 1 ${design[@]+"${design[@]}"}
}
xcrun --sdk macosx swiftc "$root/Assets/DeckIcon.swift" -o "$scratch/brand"
"$scratch/brand" "$catalog" "$root/Docs/gladios.png"
# The largest in-app mark is 84 pt at 3x. Preserve the same rounded
# edge as the Home Screen, with no new effects or compositing at runtime.
# Never resolve the old asset name, including in Xcode and preview builds
# that still have a previous asset catalog on disk. This is a staged catalog,
# not the upstream source. Only retire the two known upstream image files.
mark="$catalog/GLaDiOSMark.imageset"
mkdir -p "$mark"
render_gladios_mark 256 "$mark/GLaDiOSMark.png"
cat > "$mark/Contents.json" <<'JSON'
{
  "images": [{"filename": "GLaDiOSMark.png", "idiom": "universal"}],
  "info": {"author": "xcode", "version": 1},
  "properties": {"template-rendering-intent": "original"}
}
JSON
python3 -B - "$catalog" <<'PY'
from pathlib import Path
import sys
old = Path(sys.argv[1]) / "BCDLogo.imageset"
if old.exists():
    if old.is_symlink() or {p.name for p in old.iterdir()} != {"Contents.json", "BCDLogo.png"}:
        raise ValueError("Unexpected contents in the old mark image set")
    for file in old.iterdir():
        file.unlink()
    old.rmdir()
PY
if [[ $# -gt 0 ]]; then exit 0; fi

# Ship the Icon Composer document and only the mark referenced by the UI.
output="$work/private/icons"
mkdir -p "$output" "$work/private/screens"
subset="$scratch/Assets.xcassets"
mkdir -p "$subset"
cp -R "$catalog/Contents.json" "$mark" "$subset/"
xcrun --sdk iphoneos actool "$subset" "$document" --app-icon AppIcon \
    --output-partial-info-plist "$output/icons.plist" --output-format human-readable-text \
    --notices --warnings --platform iphoneos --minimum-deployment-target 18.0 \
    --target-device iphone --target-device ipad --compress-pngs --compile "$output"
for f in Assets.car AppIcon60x60@2x.png AppIcon76x76@2x~ipad.png;do test -s "$output/$f";done
render_gladios_mark 196 "$work/private/screens/icon-preview.png"
