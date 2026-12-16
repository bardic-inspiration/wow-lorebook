#!/bin/sh
# The gate (AGENTS.md "Commands"): addon tests under Lua 5.1, then the companion's
# pytest suite, headless. Modifies no tracked files. CI runs the same script.
set -eu
ROOT=$(cd "$(dirname "$0")/.." && pwd)
cd "$ROOT"

LUA=""
for c in lua5.1 luajit lua; do
    if command -v "$c" >/dev/null 2>&1; then LUA=$c; break; fi
done
if [ -z "$LUA" ]; then
    echo "check: no Lua 5.1 interpreter found (install lua5.1)" >&2
    exit 1
fi

echo "== addon tests ($LUA)"
"$LUA" addon/tests/test_addon.lua

echo "== companion tests"
cd companion
QT_QPA_PLATFORM=offscreen python -m pytest -q -p no:cacheprovider
