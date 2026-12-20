"""Tidbits: short, sourced deep cuts that add to what the player sees (docs/tidbits.md).

Two kinds of build (D-27, D-29):

- public: the database published as a release. Tidbits from the wiki (CC BY-SA, credited) only, and
  none of Blizzard's game text elsewhere either: no quest log text, no NPC speech. `verify` proves it.
- local: built on the player's own machine. Adds tidbits quoted from the game text (the
  cmangos/classic-db dump, read by lorebook.ingest.gametext), the hand-written tidbits drawn from it
  (kept out of git, in data/local/), and puts back the quest log text and NPC speech.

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
# Our own extrapolation from cited wiki lore: connections and implications drawn from the sources,
# never new events (D-30). Always names its basis in source_ref and source_url.
DERIVED_KINDS = ("derivative",)
NARRATED_ERAS = ("classic", "rpg")

SCHEMA = """
CREATE TABLE IF NOT EXISTS tidbits (
    id              TEXT PRIMARY KEY,   -- stable slug
    entity_type     TEXT NOT NULL,      -- zone | dungeon | subzone | npc
    entity_key      TEXT NOT NULL,      -- area ID or NPC ID, as in fact_cards
    text            TEXT NOT NULL,      -- one or two sentences
    source_kind     TEXT NOT NULL,      -- quest_text | book | npc_line | item_text | wiki_* | derivative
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


def is_derivative(t: dict) -> bool:
    """True for a tidbit we extrapolated from the wiki in our own words, rather than one it states."""
    return t["source_kind"] in DERIVED_KINDS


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
        if is_derivative(t) and not (t.get("source_url", "").startswith("https://") and t.get("source_ref")):
            raise ValueError(f"derivative tidbit {t['id']} must cite its basis (source_url and source_ref)")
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
def load_local_seed(path: Path | None) -> list[dict]:
    """The hand-written game-text tidbits, kept out of git (data/local/tidbits.json); [] if absent."""
    return load_seed(path) if path and Path(path).exists() else []


def add_game_text(conn: sqlite3.Connection, seed: list[dict], dump_dir: Path, dump: Path | None = None,
                  progress=print) -> dict[str, int]:
    """Local builds: put the game text into a database. From the pinned classic-db dump (downloaded
    into dump_dir once, or the `dump` given): quoted tidbits, the quest log's text and NPC speech;
    plus the hand-written tidbits drawn from game text in `seed`. Returns counts of each."""
    from . import gametext

    create(conn)
    seed_written, _, _ = ingest(conn, [t for t in seed if is_game_text(t)], local=True)
    dump = Path(dump) if dump else gametext.ensure_dump(dump_dir, progress=progress)
    tables = gametext.read_dump(dump)
    progress(f"game text: {gametext.dump_summary(tables)}")
    quoted, _, _ = ingest(conn, gametext.gametext_tidbits(conn, tables), local=True)
    return {"hand-written": seed_written, "quoted": quoted,
            "quests": gametext.restore_quest_text(conn, tables),
            "npc quotes": gametext.restore_npc_quotes(conn, tables)}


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


GAME_TEXT_SECTIONS = ("gossip", "on-click", "adventure guide", "quote", "quotes", "speech", "dialogue")
_GENERATED = {"npc": "Slay {}", "object": "Use {}", "item": "Obtain {}"}


def _count(conn: sqlite3.Connection, sql: str, *args) -> int:
    try:
        return conn.execute(sql, args).fetchone()[0]
    except sqlite3.OperationalError:
        return 0


def game_text_report(conn: sqlite3.Connection) -> dict[str, int]:
    """Where a database holds Blizzard's game text, by kind; all zeros for a clean public build."""
    labels = 0
    try:
        for (cj,) in conn.execute("SELECT coords_json FROM quests"):
            for o in json.loads(cj or "{}").get("objectives", []):
                made = _GENERATED[o["type"]].format(o.get("name")) if o.get("type") in _GENERATED else "Explore the area"
                labels += o.get("text") not in (None, made)
    except sqlite3.OperationalError:
        pass
    heads = " OR ".join("lower(full_text) LIKE ?" for _ in GAME_TEXT_SECTIONS)
    sections = _count(conn, f"SELECT COUNT(*) FROM lore_entries WHERE {heads}",
                      *[f"%\n\n{s}\n%" for s in GAME_TEXT_SECTIONS])
    return {"tidbits": game_text_rows(conn),
            "library snippets": _count(conn, "SELECT COUNT(*) FROM lib_snippets WHERE source_kind NOT IN ('wiki', 'derivative')"),
            "quest text": _count(conn, "SELECT COUNT(*) FROM quests WHERE text IS NOT NULL AND text != ''"),
            "objective labels": labels,
            "npc quotes": _count(conn, "SELECT COUNT(*) FROM npcs WHERE quotes_json IS NOT NULL AND quotes_json != '[]'"),
            "lore sections": sections}


def set_mode(conn: sqlite3.Connection, local: bool) -> None:
    """Record the build mode; a public build must hold no game text."""
    found = {k: n for k, n in game_text_report(conn).items() if n} if not local else {}
    if found:
        raise PublicBuildError(f"public build holds game text: {json.dumps(found)}")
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
    found = game_text_report(conn)
    report = (f"{path}: build={mode}, tidbits={json.dumps(counts(conn))}, "
              f"game text={json.dumps(found)}")
    conn.close()
    return (mode != "public" or not any(found.values())), report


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
