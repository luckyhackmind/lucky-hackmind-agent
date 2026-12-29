#!/usr/bin/env bash
# Build the GitHub Pages site in _site/ (used by every workflow that deploys Pages):
#   - image cards           docs/
#   - one-off videos        output/videos/<name>/video.mp4  -> videos/<name>.mp4
#   - daily videos          output/<date>/video.mp4         -> videos/<date>.mp4  (made in this run)
#   - today's and yesterday's daily videos that are already online stay online
#     (daily videos are not kept in git, so they are copied from the live site).
set -euo pipefail
rm -rf _site && cp -r docs _site && mkdir -p _site/videos
for f in output/videos/*/video.mp4 output/20*/video.mp4; do
  [ -f "$f" ] && cp "$f" "_site/videos/$(basename "$(dirname "$f")").mp4"
done
owner="${GITHUB_REPOSITORY%%/*}"; repo="${GITHUB_REPOSITORY#*/}"
base="https://${owner,,}.github.io/${repo}"
for d in "$(TZ=Asia/Tokyo date +%F)" "$(TZ=Asia/Tokyo date -d yesterday +%F)"; do
  if [ ! -f "_site/videos/$d.mp4" ]; then
    curl -fsSL "$base/videos/$d.mp4" -o "_site/videos/$d.mp4" 2>/dev/null || rm -f "_site/videos/$d.mp4"
  fi
done
ls -la _site/videos
