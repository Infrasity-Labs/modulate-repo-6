#!/usr/bin/env bash
# Render docs/images/src/*.html to docs/images/*.png with headless Chrome (2x).
set -euo pipefail
cd "$(dirname "$0")/.."
CHROME="${CHROME:-/Applications/Google Chrome.app/Contents/MacOS/Google Chrome}"
render() { # name width height
  "$CHROME" --headless=new --disable-gpu --hide-scrollbars --force-device-scale-factor=2 \
    --window-size="$2,$3" --screenshot="$PWD/docs/images/$1.png" "file://$PWD/docs/images/src/$1.html" >/dev/null 2>&1
}
render banner 1200 320
render pipeline 1200 500
render replay 1156 400
render leaktest 1156 500
