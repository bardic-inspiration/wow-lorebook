"""SQLite schema and queries for the lore database (FTS5 for deterministic keyword lookup)."""
from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

SCHEMA = """
PRAGMA journal_mode = WAL;

CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);

CREATE TABLE IF NOT EXISTS zones (
    area_id        INTEGER PRIMARY KEY,
    name           TEXT NOT NULL,
    parent_area_id INTEGER,          -- outdoor subzone -> zone; instance subzone -> instance area
    ui_map_id      INTEGER,
    instance_id    INTEGER,          -- instance map ID (GetInstanceInfo) for dungeon areas
    continent      TEXT,
    name_crc32     INTEGER NOT NULL  -- CRC-32 of the English name, matches the strip's subzone hash
);
CREATE INDEX IF NOT EXISTS zones_crc ON zones(name_crc32);
CREATE INDEX IF NOT EXISTS zones_uimap ON zones(ui_map_id);

CREATE TABLE IF NOT EXISTS lore_entries (
    id           INTEGER PRIMARY KEY,
    entity_type  TEXT NOT NULL,      -- zone | subzone | dungeon | npc | faction | quest | topic
    entity_key   TEXT NOT NULL,      -- area ID, NPC ID, quest ID or a slug
    title        TEXT NOT NULL,
    summary      TEXT,
    full_text    TEXT,
    source_url   TEXT NOT NULL,
    source_name  TEXT,
    license      TEXT,
    retrieved_at TEXT,
    UNIQUE (entity_type, entity_key, source_url)
);
CREATE INDEX IF NOT EXISTS lore_key ON lore_entries(entity_type, entity_key);

CREATE VIRTUAL TABLE IF NOT EXISTS lore_fts USING fts5(
    title, summary, full_text, content='lore_entries', content_rowid='id', tokenize='porter unicode61'
);
CREATE TRIGGER IF NOT EXISTS lore_ai AFTER INSERT ON lore_entries BEGIN
    INSERT INTO lore_fts(rowid, title, summary, full_text) VALUES (new.id, new.title, new.summary, new.full_text);
END;
CREATE TRIGGER IF NOT EXISTS lore_ad AFTER DELETE ON lore_entries BEGIN
    INSERT INTO lore_fts(lore_fts, rowid, title, summary, full_text) VALUES ('delete', old.id, old.title, old.summary, old.full_text);
END;
CREATE TRIGGER IF NOT EXISTS lore_au AFTER UPDATE ON lore_entries BEGIN
    INSERT INTO lore_fts(lore_fts, rowid, title, summary, full_text) VALUES ('delete', old.id, old.title, old.summary, old.full_text);
    INSERT INTO lore_fts(rowid, title, summary, full_text) VALUES (new.id, new.title, new.summary, new.full_text);
END;

-- Hand-written fact cards (data/seed/fact_cards.json), one row per entity the card applies to.
CREATE TABLE IF NOT EXISTS fact_cards (
    entity_type  TEXT NOT NULL,      -- zone | subzone | dungeon | npc
    entity_key   TEXT NOT NULL,      -- area ID or NPC ID
    name         TEXT NOT NULL,
    identity     TEXT NOT NULL,      -- one line: what this is
    facts_json   TEXT NOT NULL,      -- short sourced facts, most telling first
    mood_json    TEXT,               -- a few mood words
    people_json  TEXT,               -- notable people
    hook         TEXT,               -- what a traveller could do here, if anything
    sources_json TEXT,               -- source page URLs
    origin       TEXT,               -- authored
    PRIMARY KEY (entity_type, entity_key)
);

CREATE TABLE IF NOT EXISTS quests (
    quest_id        INTEGER PRIMARY KEY,
    title           TEXT NOT NULL,
    giver_npc_id    INTEGER,
    giver_object_id INTEGER,
    finisher_npc_id INTEGER,
    text            TEXT,            -- objective summary text from the quest log
    objectives      TEXT,            -- readable objective lines, newline separated
    coords_json     TEXT,            -- {"start":{zone:[[x,y]]},"end":...,"objectives":[...]} map %
    zone_area_id    INTEGER,
    min_level       INTEGER,
    quest_level     INTEGER,
    races_mask      INTEGER
);
CREATE INDEX IF NOT EXISTS quests_zone ON quests(zone_area_id);
CREATE INDEX IF NOT EXISTS quests_giver ON quests(giver_npc_id);

CREATE TABLE IF NOT EXISTS npcs (
    npc_id           INTEGER PRIMARY KEY,
    name             TEXT NOT NULL,
    subname          TEXT,
    faction          TEXT,           -- Alliance | Horde | Alliance and Horde | Hostile
    faction_template INTEGER,
    zone_id          INTEGER,
    min_level        INTEGER,
    max_level        INTEGER,
    rank             INTEGER,
    spawns_json      TEXT,
    quest_starts_json TEXT,
    quest_ends_json  TEXT,
    lore_summary     TEXT,
    quotes_json      TEXT
);
CREATE INDEX IF NOT EXISTS npcs_zone ON npcs(zone_id);

CREATE TABLE IF NOT EXISTS items (item_id INTEGER PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS objects (object_id INTEGER PRIMARY KEY, name TEXT NOT NULL, zone_id INTEGER, spawns_json TEXT);
"""


def connect(path: str | Path, readonly: bool = False) -> sqlite3.Connection:
    if readonly:
        conn = sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True, check_same_thread=False)
    else:
        conn = sqlite3.connect(str(path), check_same_thread=False)
        conn.executescript(SCHEMA)
    conn.row_factory = sqlite3.Row
    return conn


@dataclass
class LoreHit:
    entity_type: str
    entity_key: str
    title: str
    summary: str
    full_text: str
    source_url: str


def _fts_query(text: str) -> str:
    """Turn free text into a safe FTS5 OR query of quoted terms."""
    words = [w for w in re.findall(r"[\w']+", text.lower()) if len(w) > 2]
    stop = {"the", "and", "for", "with", "you", "your", "this", "that", "are", "was", "from", "what"}
    words = [w.replace("'", "") for w in words if w not in stop]
    return " OR ".join(f'"{w}"' for w in dict.fromkeys(words))


class LoreDB:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.conn = connect(self.path, readonly=True)

    # ---- zones -------------------------------------------------------------------------
    def zone(self, area_id: int) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM zones WHERE area_id=?", (area_id,)).fetchone()

    def area_for_ui_map(self, ui_map_id: int) -> int | None:
        row = self.conn.execute(
            "SELECT area_id FROM zones WHERE ui_map_id=? ORDER BY parent_area_id IS NOT NULL, area_id LIMIT 1",
            (ui_map_id,)).fetchone()
        return row[0] if row else None

    def area_for_instance(self, instance_id: int) -> int | None:
        row = self.conn.execute(
            "SELECT area_id FROM zones WHERE instance_id=? ORDER BY parent_area_id IS NOT NULL LIMIT 1",
            (instance_id,)).fetchone()
        return row[0] if row else None

    def subzone_by_hash(self, crc: int, parent_area_id: int | None = None) -> sqlite3.Row | None:
        if not crc:
            return None
        rows = self.conn.execute("SELECT * FROM zones WHERE name_crc32=?", (crc,)).fetchall()
        if parent_area_id is not None:
            for r in rows:
                if r["parent_area_id"] == parent_area_id or r["area_id"] == parent_area_id:
                    return r
        return rows[0] if rows else None

    # ---- lore --------------------------------------------------------------------------
    def lore_for(self, entity_type: str, entity_key: str | int) -> list[LoreHit]:
        rows = self.conn.execute(
            "SELECT * FROM lore_entries WHERE entity_type=? AND entity_key=? ORDER BY id",
            (entity_type, str(entity_key))).fetchall()
        return [self._hit(r) for r in rows]

    def search(self, text: str, limit: int = 5, entity_types: Iterable[str] | None = None) -> list[LoreHit]:
        q = _fts_query(text)
        if not q:
            return []
        sql = ("SELECT e.* FROM lore_fts f JOIN lore_entries e ON e.id=f.rowid WHERE lore_fts MATCH ?")
        args: list = [q]
        if entity_types:
            types = list(entity_types)
            sql += f" AND e.entity_type IN ({','.join('?' * len(types))})"
            args += types
        sql += " ORDER BY bm25(lore_fts, 10.0, 3.0, 1.0) LIMIT ?"
        args.append(limit)
        return [self._hit(r) for r in self.conn.execute(sql, args).fetchall()]

    @staticmethod
    def _hit(r: sqlite3.Row) -> LoreHit:
        return LoreHit(r["entity_type"], r["entity_key"], r["title"], r["summary"] or "", r["full_text"] or "",
                       r["source_url"])

    def card(self, entity_type: str, entity_key: str | int) -> dict | None:
        """The authored fact card for an entity, or None (also for databases built before cards)."""
        try:
            r = self.conn.execute("SELECT * FROM fact_cards WHERE entity_type=? AND entity_key=?",
                                  (entity_type, str(entity_key))).fetchone()
        except sqlite3.OperationalError:
            return None
        if r is None:
            return None
        return {"type": r["entity_type"], "key": r["entity_key"], "name": r["name"], "identity": r["identity"],
                "facts": json.loads(r["facts_json"] or "[]"), "mood": json.loads(r["mood_json"] or "[]"),
                "people": json.loads(r["people_json"] or "[]"), "hook": r["hook"] or "",
                "sources": json.loads(r["sources_json"] or "[]"), "origin": r["origin"] or "authored"}

    def tidbits(self, entity_types: Iterable[str], entity_key: str | int) -> list[dict]:
        """Tidbits for an entity, in ID order ([] for databases built before tidbits)."""
        types = list(entity_types)
        try:
            rows = self.conn.execute(
                f"SELECT * FROM tidbits WHERE entity_type IN ({','.join('?' * len(types))}) AND entity_key=? "
                "ORDER BY id", (*types, str(entity_key))).fetchall()
        except sqlite3.OperationalError:
            return []
        return [dict(r) for r in rows]

    # ---- quests / npcs ----------------------------------------------------------------------
    def quest(self, quest_id: int) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM quests WHERE quest_id=?", (quest_id,)).fetchone()

    def quests(self, quest_ids: Iterable[int]) -> list[sqlite3.Row]:
        ids = list(quest_ids)
        if not ids:
            return []
        rows = self.conn.execute(f"SELECT * FROM quests WHERE quest_id IN ({','.join('?' * len(ids))})", ids).fetchall()
        order = {q: i for i, q in enumerate(ids)}
        return sorted(rows, key=lambda r: order[r["quest_id"]])

    def npc(self, npc_id: int) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM npcs WHERE npc_id=?", (npc_id,)).fetchone()

    def hover_name(self, crc24: int) -> str:
        """The NPC or object name a hovered-name hash stands for ('' if unknown or ambiguous)."""
        if not crc24:
            return ""
        try:
            rows = self.conn.execute("SELECT DISTINCT name FROM hover_names WHERE crc24=?", (crc24,)).fetchall()
        except sqlite3.OperationalError:
            return ""
        return rows[0][0] if len(rows) == 1 else ""

    def quests_near(self, quest_ids: Iterable[int], area_id: int, x: float, y: float,
                    radius: float = 6.0) -> list[tuple[sqlite3.Row, str, float]]:
        """Active quests with a start, end or objective point within `radius` map-% of (x, y) in `area_id`.

        Returns (quest row, what is near, distance) sorted by distance."""
        out = []
        key = str(area_id)
        for q in self.quests(quest_ids):
            coords = json.loads(q["coords_json"] or "{}")
            best: tuple[float, str] | None = None
            candidates = [("quest giver", coords.get("start", {})), ("turn-in", coords.get("end", {}))]
            candidates += [(o.get("text") or o.get("name", "objective"), o.get("spawns", {}))
                           for o in coords.get("objectives", [])]
            for label, spawns in candidates:
                for px, py in spawns.get(key, []):
                    d = ((px - x) ** 2 + (py - y) ** 2) ** 0.5
                    if d <= radius and (best is None or d < best[0]):
                        best = (d, label)
            if best:
                out.append((q, best[1], best[0]))
        return sorted(out, key=lambda t: t[2])

    def stats(self) -> dict:
        out = {}
        for t in ("zones", "lore_entries", "fact_cards", "tidbits", "lib_entities", "lib_snippets", "quests", "npcs",
                  "items", "objects"):
            try:
                out[t] = self.conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            except sqlite3.OperationalError:
                out[t] = 0
        return out
