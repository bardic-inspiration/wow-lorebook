#!/bin/sh
# Fetch the pinned Questie and QuestieDB checkouts (GPL-3.0) into .sources/ and run
# QuestieDB's own Forever export (data + inherited, generated and authored corrections).
# Usage: scripts/fetch_sources.sh [lua-interpreter]
set -eu
ROOT=$(cd "$(dirname "$0")/.." && pwd)
SRC="$ROOT/.sources"
QUESTIE_REV=59c19e632c70d92f11490f5627a3aba8fb998da0
QUESTIEDB_REV=766b8de76b3c678417b0cdcc86e498171992a7e0
mkdir -p "$SRC"

fetch() { # name url rev
    if [ ! -d "$SRC/$1/.git" ]; then git clone --filter=blob:none "$2" "$SRC/$1"; fi
    git -C "$SRC/$1" fetch --quiet origin "$3" || true
    git -C "$SRC/$1" checkout --quiet "$3"
}
fetch Questie https://github.com/Questie/Questie.git "$QUESTIE_REV"
fetch QuestieDB https://github.com/Questie/QuestieDB.git "$QUESTIEDB_REV"

LUA=${1:-}
if [ -z "$LUA" ]; then
    for c in lua5.1 luajit lua "$SRC/QuestieDB/tools/lua-binary/linux-x64/lua"; do
        if command -v "$c" >/dev/null 2>&1 || [ -x "$c" ]; then LUA=$c; break; fi
    done
fi
echo "Using Lua: $LUA"
(cd "$SRC/QuestieDB" && "$LUA" tools/export-forever.lua --include-authored)
"$LUA" "$ROOT/scripts/export_questie.lua" "$SRC" "$ROOT/data/build"
printf '{"questie": "%s", "questiedb": "%s", "export": "tools/export-forever.lua --include-authored"}\n' \
    "$QUESTIE_REV" "$QUESTIEDB_REV" > "$ROOT/data/build/sources.json"
