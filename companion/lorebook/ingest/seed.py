"""Load the hand-written lore seed (data/seed/lore_seed.json) into lore_entries."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from ..protocol import crc32
from .wiki import LICENSE


def add_synthetic_subzone(conn: sqlite3.Connection, name: str, parent: str | None) -> str | None:
    """Questie's zone lookups omit rooms inside instances (e.g. Moonshrine Ruins). The strip only
    sends a CRC-32 of the subzone text, so a synthetic row (negative area ID) is enough to match it."""
    if not parent:
        return None
    p = conn.execute("SELECT * FROM zones WHERE name=? ORDER BY parent_area_id IS NOT NULL LIMIT 1", (parent,)).fetchone()
    if not p:
        return None
    crc = crc32(name)
    # the ID includes the parent, so a name used in two zones (e.g. The Canals) gets two rows
    area_id = -(crc32(f"{p['area_id']}/{name}") % 2_000_000_000) - 1
    conn.execute("INSERT OR REPLACE INTO zones(area_id, name, parent_area_id, ui_map_id, instance_id, continent, "
                 "name_crc32) VALUES (?,?,?,?,?,?,?)",
                 (area_id, name, p["area_id"], p["ui_map_id"], p["instance_id"], p["continent"], crc))
    return str(area_id)


def resolve_key(conn: sqlite3.Connection, entry: dict) -> str | None:
    etype, name = entry["entity_type"], entry["name"]
    if etype == "npc":
        row = conn.execute("SELECT npc_id FROM npcs WHERE name=? ORDER BY quest_starts_json<>'[]' DESC, npc_id LIMIT 1",
                           (name,)).fetchone()
        return str(row[0]) if row else None
    if etype in ("zone", "dungeon"):
        row = conn.execute("SELECT area_id FROM zones WHERE name=? ORDER BY parent_area_id IS NOT NULL, area_id LIMIT 1",
                           (name,)).fetchone()
        return str(row[0]) if row else None
    if etype == "subzone":
        parent = entry.get("parent")
        rows = conn.execute("SELECT z.area_id, p.name AS parent_name, z.parent_area_id FROM zones z "
                            "LEFT JOIN zones p ON p.area_id=z.parent_area_id WHERE z.name=?", (name,)).fetchall()
        for r in rows:
            if parent is None or r["parent_name"] == parent:
                return str(r["area_id"])
        if rows:
            return str(rows[0]["area_id"])
        return add_synthetic_subzone(conn, name, parent)
    return entry.get("entity_key")


def ingest_seed(conn: sqlite3.Connection, seed_path: Path) -> tuple[int, list[str]]:
    data = json.loads(Path(seed_path).read_text(encoding="utf-8"))
    loaded, unresolved = 0, []
    for e in data["entries"]:
        key = resolve_key(conn, e)
        if key is None:
            unresolved.append(f"{e['entity_type']}:{e['name']}")
            continue
        conn.execute(
            "INSERT OR REPLACE INTO lore_entries(entity_type, entity_key, title, summary, full_text, source_url, "
            "source_name, license, retrieved_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (e["entity_type"], key, e["title"], e["summary"], e["full_text"], e["source_url"],
             "seed (paraphrased)", LICENSE + " (attributed summary)", data.get("retrieved_at")))
        if e["entity_type"] == "npc":
            conn.execute("UPDATE npcs SET lore_summary=COALESCE(lore_summary, ?) WHERE npc_id=?", (e["summary"], int(key)))
        loaded += 1
    conn.commit()
    return loaded, unresolved


def drop_seed_where_scraped(conn, seed_source: str = "seed (paraphrased)") -> int:
    """Remove seed placeholders for entities that now have a scraped entry of their own."""
    cur = conn.execute(
        "DELETE FROM lore_entries WHERE source_name=? AND EXISTS (SELECT 1 FROM lore_entries w "
        "WHERE w.entity_type=lore_entries.entity_type AND w.entity_key=lore_entries.entity_key "
        "AND w.source_name<>?)", (seed_source, seed_source))
    conn.commit()
    return cur.rowcount
