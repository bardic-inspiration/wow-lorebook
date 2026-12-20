"""Load the lore library (data/lore/<zone>/) into the database, checking it as it goes.

    data/lore/<zone-slug>/entities.json      the zone's entities
    data/lore/<zone-slug>/snippets/*.json    snippets, one file per group (fauna, people, ...)

The format and the authoring rules are in docs/lore-library.md. `load_library` returns problems
(the build fails on any) and warnings (NPC names the Questie data doesn't have; printed only).

    python -m lorebook.ingest.library --check          # check data/lore without building
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from dataclasses import dataclass, field
from pathlib import Path

from ..library import ERAS, FACETS, KINDS, SOURCE_KINDS
from ..protocol import hover_hash

SCHEMA = """
CREATE TABLE IF NOT EXISTS lib_entities (
    id           TEXT PRIMARY KEY,   -- 'stv/fauna/tigers'
    zone_area    INTEGER,            -- the zone the file is for
    kind         TEXT NOT NULL,      -- library.KINDS
    name         TEXT NOT NULL,
    parent       TEXT,
    summary      TEXT,               -- one line, shown to the inspect query
    areas_json   TEXT,               -- place entities: area IDs they stand for
    where_json   TEXT,               -- subzone area IDs where it is found; [] = the whole zone
    related_json TEXT                -- [{"to": id, "rel": "hunted by"}]
);
CREATE TABLE IF NOT EXISTS lib_names (crc24 INTEGER NOT NULL, entity_id TEXT NOT NULL, name TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS lib_names_crc ON lib_names(crc24);
CREATE TABLE IF NOT EXISTS lib_npcs (npc_id INTEGER PRIMARY KEY, entity_id TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS lib_snippets (
    id          TEXT PRIMARY KEY,
    about       TEXT NOT NULL,       -- entity id
    also_json   TEXT,                -- other entity ids it names
    facets_json TEXT NOT NULL,       -- library.FACETS
    obscurity   INTEGER NOT NULL,    -- 1 well known .. 3 a deep cut
    text        TEXT NOT NULL,
    sources_json TEXT NOT NULL,      -- wiki page URLs
    source_kind TEXT NOT NULL,       -- wiki | derivative
    basis       TEXT,                -- derivative: what it is drawn from
    era         TEXT NOT NULL,       -- classic | rpg
    where_json  TEXT                 -- subzone area IDs it is limited to; [] = anywhere
);
-- Names a tooltip can show (NPCs, objects), so a hovered name the library lacks can still be named
-- to the inspect query.
CREATE TABLE IF NOT EXISTS hover_names (crc24 INTEGER NOT NULL, name TEXT NOT NULL, kind TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS hover_names_crc ON hover_names(crc24);
"""

ID_RE = re.compile(r"^[a-z0-9]+(?:[/-][a-z0-9]+)*$")
TEXT_MIN, TEXT_MAX = 40, 360
SOURCE_PREFIX = "https://warcraft.wiki.gg/wiki/"


@dataclass
class Result:
    entities: int = 0
    snippets: int = 0
    npcs: int = 0
    names: int = 0
    zones: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def create(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)


def _zone(conn: sqlite3.Connection, name: str):
    return conn.execute("SELECT * FROM zones WHERE name=? AND parent_area_id IS NULL ORDER BY area_id LIMIT 1",
                        (name,)).fetchone()


def _areas(conn: sqlite3.Connection, zone_area: int, zone_name: str, name: str) -> list[int]:
    """Area IDs called `name` in this zone: the zone itself, or its subzones (a name can have two)."""
    if name == zone_name:
        return [zone_area]
    rows = conn.execute("SELECT area_id FROM zones WHERE name=? AND parent_area_id=? ORDER BY area_id",
                        (name, zone_area)).fetchall()
    return [r[0] for r in rows]


def _npc_ids(conn: sqlite3.Connection, name: str, zone_area: int) -> list[int]:
    rows = conn.execute("SELECT npc_id FROM npcs WHERE name=? AND zone_id=? ORDER BY npc_id",
                        (name, zone_area)).fetchall()
    if not rows:
        rows = conn.execute("SELECT npc_id FROM npcs WHERE name=? ORDER BY npc_id", (name,)).fetchall()
    return [r[0] for r in rows]


def read_zone(folder: Path) -> tuple[dict, list[dict], list[str]]:
    """(entities file, snippets, problems) for one zone folder, before anything touches a database."""
    problems: list[str] = []
    try:
        ents = json.loads((folder / "entities.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return {}, [], [f"{folder.name}/entities.json: {exc}"]
    snippets: list[dict] = []
    for f in sorted((folder / "snippets").glob("*.json")):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except ValueError as exc:
            problems.append(f"{folder.name}/snippets/{f.name}: {exc}")
            continue
        for s in data.get("snippets", []):
            s = dict(s)
            s["_file"] = f"{folder.name}/snippets/{f.name}"
            snippets.append(s)
    return ents, snippets, problems


def check_zone(ents: dict, snippets: list[dict]) -> list[str]:
    """Structural checks that need no database (the rules in docs/lore-library.md "Rules")."""
    problems = []
    entities = ents.get("entities", [])
    ids = [e.get("id", "") for e in entities]
    known = set(ids)
    for dup in sorted({i for i in ids if ids.count(i) > 1}):
        problems.append(f"entity {dup}: defined twice")
    for e in entities:
        eid = e.get("id", "")
        where = f"entity {eid or '?'}"
        if not ID_RE.match(eid):
            problems.append(f"{where}: id must be lower-case words joined by / or -")
        if e.get("kind") not in KINDS:
            problems.append(f"{where}: kind {e.get('kind')!r} is not one of {', '.join(KINDS)}")
        if not e.get("name"):
            problems.append(f"{where}: no name")
        if e.get("parent") and e["parent"] not in known:
            problems.append(f"{where}: parent {e['parent']} is not an entity")
        if e.get("kind") == "place" and not e.get("area"):
            problems.append(f"{where}: a place needs the area it stands for")
        for r in e.get("related", []):
            if r.get("to") not in known:
                problems.append(f"{where}: related {r.get('to')} is not an entity")
        if not e.get("summary"):
            problems.append(f"{where}: no summary")
    sids = [s.get("id", "") for s in snippets]
    for dup in sorted({i for i in sids if sids.count(i) > 1}):
        problems.append(f"snippet {dup}: defined twice")
    for s in snippets:
        where = f"snippet {s.get('id') or '?'} ({s.get('_file', '')})"
        if not ID_RE.match(s.get("id", "")):
            problems.append(f"{where}: id must be lower-case words joined by -")
        if s.get("about") not in known:
            problems.append(f"{where}: about {s.get('about')} is not an entity")
        for o in s.get("also", []):
            if o not in known:
                problems.append(f"{where}: also {o} is not an entity")
        facets = s.get("facets") or []
        if not facets or any(f not in FACETS for f in facets):
            problems.append(f"{where}: facets {facets} must be 1+ of {', '.join(FACETS)}")
        if s.get("obscurity") not in (1, 2, 3):
            problems.append(f"{where}: obscurity must be 1, 2 or 3")
        text = s.get("text", "")
        if not TEXT_MIN <= len(text) <= TEXT_MAX:
            problems.append(f"{where}: text is {len(text)} characters; keep it {TEXT_MIN}-{TEXT_MAX}")
        if '"' in text or "\u201c" in text:
            problems.append(f"{where}: no quotation marks; write it in our own words")
        kind = s.get("source_kind", "wiki")
        if kind not in SOURCE_KINDS:
            problems.append(f"{where}: source_kind {kind!r} is not one of {', '.join(SOURCE_KINDS)}"
                            " (game text never goes in data/lore)")
        if kind == "derivative" and not s.get("basis"):
            problems.append(f"{where}: a derivative snippet needs its basis")
        sources = s.get("sources") or []
        if not sources or any(not str(u).startswith(SOURCE_PREFIX) for u in sources):
            problems.append(f"{where}: sources must be warcraft.wiki.gg page URLs")
        if s.get("era", "classic") not in ERAS:
            problems.append(f"{where}: era must be one of {', '.join(ERAS)}")
    return problems


def load_library(conn: sqlite3.Connection, root: Path) -> Result:
    """Load every zone folder under `root` (data/lore). Clears the library tables first."""
    create(conn)
    for t in ("lib_entities", "lib_names", "lib_npcs", "lib_snippets"):
        conn.execute(f"DELETE FROM {t}")
    res = Result()
    for folder in sorted(p for p in Path(root).iterdir() if p.is_dir()) if Path(root).is_dir() else []:
        ents, snippets, problems = read_zone(folder)
        res.problems += problems
        if not ents:
            continue
        res.problems += check_zone(ents, snippets)
        zname = ents.get("zone", "")
        zone = _zone(conn, zname)
        if zone is None:
            res.problems.append(f"{folder.name}: zone {zname!r} is not in the zone data")
            continue
        zarea = zone["area_id"]
        res.zones.append(zname)
        names = 0
        for e in ents.get("entities", []):
            eid = e.get("id", "")
            areas = _areas(conn, zarea, zname, e["area"]) if e.get("area") else []
            if e.get("area") and not areas:
                res.problems.append(f"entity {eid}: area {e['area']!r} is not in {zname}")
            where: list[int] = []
            for w in e.get("where", []):
                got = _areas(conn, zarea, zname, w)
                if not got:
                    res.problems.append(f"entity {eid}: where {w!r} is not in {zname}")
                where += got
            conn.execute("INSERT OR REPLACE INTO lib_entities VALUES (?,?,?,?,?,?,?,?,?)",
                         (eid, zarea, e.get("kind"), e.get("name", ""), e.get("parent"), e.get("summary", ""),
                          json.dumps(areas), json.dumps(where), json.dumps(e.get("related", []))))
            hover = [e.get("name", ""), *e.get("aliases", [])]
            for npc in e.get("npcs", []):
                ids = _npc_ids(conn, npc, zarea)
                if not ids:
                    res.warnings.append(f"entity {eid}: no NPC named {npc!r} in the Questie data")
                for i in ids:
                    conn.execute("INSERT OR REPLACE INTO lib_npcs VALUES (?,?)", (i, eid))
                    res.npcs += 1
                hover.append(npc)
            for i in e.get("npc_ids", []):
                conn.execute("INSERT OR REPLACE INTO lib_npcs VALUES (?,?)", (int(i), eid))
                res.npcs += 1
            for n in dict.fromkeys(h for h in hover if h):
                conn.execute("INSERT INTO lib_names VALUES (?,?,?)", (hover_hash(n), eid, n))
                names += 1
            res.entities += 1
        res.names += names
        for s in snippets:
            where = []
            for w in s.get("where", []):
                got = _areas(conn, zarea, zname, w)
                if not got:
                    res.problems.append(f"snippet {s.get('id')}: where {w!r} is not in {zname}")
                where += got
            conn.execute("INSERT OR REPLACE INTO lib_snippets VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                         (s.get("id"), s.get("about"), json.dumps(s.get("also", [])), json.dumps(s.get("facets", [])),
                          s.get("obscurity", 2), s.get("text", ""), json.dumps(s.get("sources", [])),
                          s.get("source_kind", "wiki"), s.get("basis", ""), s.get("era", "classic"),
                          json.dumps(where)))
            res.snippets += 1
    conn.commit()
    return res


def index_hover_names(conn: sqlite3.Connection) -> int:
    """Hash every NPC and object name, so the companion can say what a hovered thing was called."""
    create(conn)
    conn.execute("DELETE FROM hover_names")
    rows = []
    for table, kind in (("npcs", "npc"), ("objects", "object")):
        try:
            names = {r[0] for r in conn.execute(f"SELECT DISTINCT name FROM {table}")}
        except sqlite3.OperationalError:
            continue
        rows += [(hover_hash(n), n, kind) for n in names if n]
    conn.executemany("INSERT INTO hover_names VALUES (?,?,?)", rows)
    conn.commit()
    return len(rows)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Check the lore library files.")
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[3] / "data" / "lore")
    args = ap.parse_args(argv)
    problems, counts = [], []
    for folder in sorted(p for p in args.root.iterdir() if p.is_dir()):
        ents, snippets, probs = read_zone(folder)
        problems += probs + (check_zone(ents, snippets) if ents else [])
        counts.append(f"{folder.name}: {len(ents.get('entities', []))} entities, {len(snippets)} snippets")
    print("\n".join(counts + problems) or "no zones")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
