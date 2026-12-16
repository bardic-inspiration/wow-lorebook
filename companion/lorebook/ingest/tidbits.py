"""Tidbits: short, sourced deep cuts that add to what the player sees (docs/tidbits.md).

Two kinds of build (D-27):

- public: the database published as a release. Tidbits from the wiki (CC BY-SA, credited) only.
  Nothing taken from Blizzard's game text goes in, and `verify` proves it.
- local: built on the player's own machine. Adds tidbits from the game text itself (quoted from the
  cmangos/classic-db dump by lorebook.ingest.gametext) and the hand-written tidbits drawn from it.

    python -m lorebook.ingest.tidbits --verify data/lorebook.sqlite
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from pathlib import Path

from .wiki import LICENSE as WIKI_LICENSE
from .wiki import Page, Target, clean_wikitext, split_sections

GAME_TEXT_KINDS = ("quest_text", "book", "npc_line", "item_text")
WIKI_KINDS = ("wiki_rpg", "wiki_history", "wiki_notes")
NARRATED_ERAS = ("classic", "rpg")

SCHEMA = """
CREATE TABLE IF NOT EXISTS tidbits (
    id              TEXT PRIMARY KEY,   -- stable slug
    entity_type     TEXT NOT NULL,      -- zone | dungeon | subzone | npc
    entity_key      TEXT NOT NULL,      -- area ID or NPC ID, as in fact_cards
    text            TEXT NOT NULL,      -- one or two sentences
    source_kind     TEXT NOT NULL,      -- quest_text | book | npc_line | item_text | wiki_rpg | wiki_history
    source_ref      TEXT NOT NULL,      -- row or section: 'quest 131', 'page_text 797'
    source_url      TEXT NOT NULL,
    license         TEXT NOT NULL,
    era             TEXT NOT NULL,      -- classic | rpg (later tidbits are not built)
    obscurity       INTEGER NOT NULL,   -- 1 most players read it .. 3 a deep cut
    source_quest_id INTEGER,            -- quest whose text this comes from, if any
    context         TEXT,               -- who says it or where it is written, for quotes
    quote           INTEGER NOT NULL DEFAULT 0  -- 1: the game's own words; 0: our words
);
CREATE INDEX IF NOT EXISTS tidbits_entity ON tidbits(entity_type, entity_key);
"""

COLUMNS = ("id", "entity_type", "entity_key", "text", "source_kind", "source_ref", "source_url", "license",
           "era", "obscurity", "source_quest_id", "context", "quote")


class PublicBuildError(RuntimeError):
    pass


def is_game_text(t: dict) -> bool:
    """True for a tidbit taken from Blizzard's game text, in the game's words or in ours."""
    return t["source_kind"] in GAME_TEXT_KINDS or "blizzard" in (t.get("license") or "").lower()


def create(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)


def _exists(conn: sqlite3.Connection, etype: str, key: str) -> bool:
    if etype == "npc":
        return conn.execute("SELECT 1 FROM npcs WHERE npc_id=?", (int(key),)).fetchone() is not None
    return conn.execute("SELECT 1 FROM zones WHERE area_id=?", (int(key),)).fetchone() is not None


def ingest(conn: sqlite3.Connection, rows: list[dict], local: bool) -> tuple[int, int, list[str]]:
    """Write tidbits. Game-text tidbits are skipped unless `local`; `later` tidbits are always
    skipped. Returns (written, left out as game text, unresolved ids)."""
    create(conn)
    written, held, unresolved = 0, 0, []
    for t in rows:
        if t.get("era") not in NARRATED_ERAS:
            continue
        if is_game_text(t) and not local:
            held += 1
            continue
        if not _exists(conn, t["entity_type"], t["entity_key"]):
            unresolved.append(t["id"])
            continue
        row = {**{c: None for c in COLUMNS}, **{k: v for k, v in t.items() if k in COLUMNS}}
        row["entity_key"] = str(row["entity_key"])
        row["quote"] = int(row["quote"] or 0)
        conn.execute(f"INSERT OR REPLACE INTO tidbits({','.join(COLUMNS)}) VALUES ({','.join('?' * len(COLUMNS))})",
                     [row[c] for c in COLUMNS])
        written += 1
    conn.commit()
    return written, held, unresolved


def load_seed(path: Path) -> list[dict]:
    """Hand-written tidbits (data/seed/tidbits.json), in our own words."""
    return json.loads(Path(path).read_text(encoding="utf-8"))["tidbits"]


# ---------------------------------------------------------------------------------------------
# Wiki: "In the RPG" sections (public)
# ---------------------------------------------------------------------------------------------
_SENT = re.compile(r"(?<=[.!?])\s+(?=[A-Z\"'])")


def rpg_text(clean: str, max_chars: int = 260) -> str:
    """The first one or two sentences of a page's "In the RPG" section, or ''."""
    for title, content in split_sections(clean):
        if title.lower() != "in the rpg":
            continue
        out = ""
        for para in content.split("\n"):
            para = para.strip()
            if not para or para.startswith("-") or para.lower().startswith(("main article", "see also")):
                continue
            for s in _SENT.split(para):
                s = s.strip()
                if len(s) < 30 or s[-1] not in ".!?":
                    continue
                if out and len(out) + 1 + len(s) > max_chars:
                    return out
                if not out and len(s) > max_chars:
                    break
                out = f"{out} {s}".strip()
            if out:
                return out
    return ""


def rpg_tidbits(targets: list[Target], pages: dict[str, Page]) -> list[dict]:
    """One tidbit per scraped entity whose page has an "In the RPG" section. These come from the
    2003-2005 Warcraft RPG books as summarised on warcraft.wiki.gg (CC BY-SA): era `rpg`, obscurity 3."""
    out, seen = [], set()
    for t in targets:
        page = pages.get(t.page_title)
        if not page:
            continue
        clean = page.clean if page.clean is not None else clean_wikitext(page.wikitext)
        text = rpg_text(clean)
        if not text or (t.entity_type, t.entity_key, text) in seen:
            continue
        seen.add((t.entity_type, t.entity_key, text))
        out.append({"id": f"rpg-{t.entity_type}-{t.entity_key}", "entity_type": t.entity_type,
                    "entity_key": t.entity_key, "text": text, "source_kind": "wiki_rpg",
                    "source_ref": f"{page.title}, In the RPG", "source_url": page.url, "license": WIKI_LICENSE,
                    "era": "rpg", "obscurity": 3, "source_quest_id": None, "context": "", "quote": 0})
    return out


def drop_unmatched_wiki(conn: sqlite3.Connection) -> int:
    """Remove wiki tidbits whose page no longer backs that entity's lore (fact cards' skip_sources)."""
    cur = conn.execute(
        "DELETE FROM tidbits WHERE source_kind='wiki_rpg' AND id LIKE 'rpg-%' AND NOT EXISTS (SELECT 1 FROM lore_entries e "
        "WHERE e.entity_type=tidbits.entity_type AND e.entity_key=tidbits.entity_key AND e.source_url=tidbits.source_url)")
    conn.commit()
    return cur.rowcount


# ---------------------------------------------------------------------------------------------
# Game text (local)
# ---------------------------------------------------------------------------------------------
def add_game_text(conn: sqlite3.Connection, seed: list[dict], dump_dir: Path, dump: Path | None = None,
                  progress=print) -> tuple[int, int]:
    """Local builds: the hand-written tidbits drawn from game text, and tidbits quoted from the game
    text itself (the pinned classic-db dump, downloaded into dump_dir once, or the `dump` given).
    Returns (seed, quoted)."""
    from . import gametext

    create(conn)
    seed_written, _, _ = ingest(conn, [t for t in seed if is_game_text(t)], local=True)
    dump = Path(dump) if dump else gametext.ensure_dump(dump_dir, progress=progress)
    tables = gametext.read_dump(dump)
    progress(f"game text: {gametext.dump_summary(tables)}")
    quoted, _, _ = ingest(conn, gametext.gametext_tidbits(conn, tables), local=True)
    return seed_written, quoted


# ---------------------------------------------------------------------------------------------
# Build mode and verification
# ---------------------------------------------------------------------------------------------
def counts(conn: sqlite3.Connection) -> dict[str, int]:
    try:
        return {k: n for k, n in conn.execute("SELECT source_kind, COUNT(*) FROM tidbits GROUP BY source_kind")}
    except sqlite3.OperationalError:
        return {}


def game_text_rows(conn: sqlite3.Connection) -> int:
    try:
        marks = ",".join("?" * len(GAME_TEXT_KINDS))
        return conn.execute(f"SELECT COUNT(*) FROM tidbits WHERE source_kind IN ({marks}) OR quote=1 "
                            "OR lower(license) LIKE '%blizzard%'", GAME_TEXT_KINDS).fetchone()[0]
    except sqlite3.OperationalError:
        return 0


def set_mode(conn: sqlite3.Connection, local: bool) -> None:
    """Record the build mode; a public build must hold no game text."""
    if not local and game_text_rows(conn):
        raise PublicBuildError(f"public build holds {game_text_rows(conn)} game-text tidbits")
    conn.executemany("INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)",
                     [("build", "local" if local else "public"), ("tidbits", json.dumps(counts(conn)))])
    conn.commit()


def verify(path: Path) -> tuple[bool, str]:
    """(ok, report) for a built database: a database marked public must hold no game-text tidbits."""
    conn = sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True)
    try:
        row = conn.execute("SELECT value FROM meta WHERE key='build'").fetchone()
    except sqlite3.OperationalError:
        row = None
    mode = row[0] if row else "unknown"
    bad = game_text_rows(conn)
    report = f"{path}: build={mode}, tidbits={json.dumps(counts(conn))}, game-text tidbits={bad}"
    conn.close()
    return (mode != "public" or bad == 0), report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Check a built lore database's tidbits.")
    ap.add_argument("--verify", type=Path, required=True, metavar="DB")
    ap.add_argument("--public", action="store_true", help="also fail unless the database is marked public")
    args = ap.parse_args(argv)
    ok, report = verify(args.verify)
    if ok and args.public and "build=public" not in report:
        ok = False
    print(report + ("" if ok else "  <- not fit to publish"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
