#!/usr/bin/env bash
# Watch Later fallback.
#
# YouTube's official Data API no longer returns Watch Later (WL) contents,
# so this script uses yt-dlp with your browser's YouTube cookies instead.
# Run it on a machine where you are logged into YouTube in a browser.
#
#   ./fetch_wl_ytdlp.sh chrome          # or: firefox edge brave chromium
#   ./fetch_wl_ytdlp.sh chrome out/watch-later.json
set -euo pipefail

browser="${1:-chrome}"
out="${2:-out/watch-later.json}"
mkdir -p "$(dirname "$out")"

command -v yt-dlp >/dev/null 2>&1 || {
  echo "yt-dlp not found. Install it first, e.g.:" >&2
  echo "  python3 -m pip install --user yt-dlp   # or: brew install yt-dlp" >&2
  exit 1
}

tmp="$(mktemp)"
yt-dlp --cookies-from-browser "$browser" \
       --flat-playlist --skip-download -J \
       "https://www.youtube.com/playlist?list=WL" > "$tmp"

count=$(jq '(.entries // []) | length' "$tmp")
mv "$tmp" "$out"
echo "Watch Later: $count video(s) -> $out"
echo "Tip: jq -r '.entries[]?.id' \"$out\" | sed 's#^#https://www.youtube.com/watch?v=#' > watch-later.urls"
