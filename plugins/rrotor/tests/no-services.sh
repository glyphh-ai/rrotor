#!/bin/sh
# The plugin calls no Glyphh service and holds no address of a rrotor: no file of the plugin names one. The
# changelog is the one exception (its history says what was removed), and this file, which has to spell them.
# The mod's test runner reads no files, so this is a script: CI runs it (.github/workflows/plugins.yml), and
# `sh tests/no-services.sh` does by hand. Exit 1, naming each file and line, when one is found.
set -eu

cd "$(dirname "$0")/.."

found="$(grep -rnIF \
  -e 'api.glyphh.ai' -e 'ada.glyphh.ai' -e 'platform.glyphh.ai' -e 'glyphh.app' -e '127.0.0.1:7777' \
  --exclude=CHANGELOG.md --exclude=no-services.sh \
  --exclude-dir=node_modules --exclude-dir=__pycache__ --exclude-dir=.ruff_cache --exclude-dir=types \
  . || true)"
# the plugin's own types/ is checked too (the generated .claude-plugin/types is the one left out above)
found="$found$(grep -nIF -e 'api.glyphh.ai' -e 'ada.glyphh.ai' -e 'platform.glyphh.ai' -e 'glyphh.app' -e '127.0.0.1:7777' types/*.d.ts || true)"

if [ -n "$found" ]; then
  printf '%s\n' "$found"
  echo "A Glyphh service or a rrotor address is named above: the plugin holds neither." >&2
  exit 1
fi
echo "ok: no Glyphh service and no rrotor address in the plugin"
