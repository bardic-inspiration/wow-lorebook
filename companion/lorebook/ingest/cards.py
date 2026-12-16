"""Fact cards: short, sourced facts per place or NPC, written by hand from the wiki pages and loaded
at build time (data/seed/fact_cards.json). The companion picks from them instead of sending whole
wiki articles to the model. Quests and entities without a card get a card built from Questie data at
query time (see lorebook.facts)."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from .seed import resolve_key


def card_keys(conn: sqlite3.Connection, card: dict) -> list[str]:
    """Entity keys a card applies to: NPC IDs as listed; for places, every entity whose lore entry
    came from the card's main source page; otherwise a lookup by name (and parent)."""
    etype = card["type"]
    if etype == "npc" and card.get("ids"):
        return [str(i) for i in card["ids"]
                if conn.execute("SELECT 1 FROM npcs WHERE npc_id=?", (i,)).fetchone()]
    if card.get("sources"):
        rows = conn.execute("SELECT DISTINCT entity_key FROM lore_entries WHERE entity_type=? AND source_url=?",
                            (etype, card["sources"][0])).fetchall()
        if rows:
            return [r[0] for r in rows]
    key = resolve_key(conn, {"entity_type": etype, "name": card["name"], "parent": card.get("parent")})
    return [key] if key is not None else []


def ingest_cards(conn: sqlite3.Connection, path: Path) -> tuple[int, list[str]]:
    """Load authored cards; drop lore entries from source pages the file marks as mismatched.
    Returns (rows written, cards that matched nothing)."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    for skip in data.get("skip_sources", []):
        conn.execute("DELETE FROM lore_entries WHERE source_url=?", (skip["url"],))
    written, unresolved = 0, []
    for card in data["cards"]:
        keys = card_keys(conn, card)
        if not keys:
            unresolved.append(f"{card['type']}:{card['name']}")
            continue
        for key in keys:
            conn.execute(
                "INSERT OR REPLACE INTO fact_cards(entity_type, entity_key, name, identity, facts_json, mood_json, "
                "people_json, hook, sources_json, origin) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (card["type"], key, card["name"], card["identity"], json.dumps(card.get("facts", [])),
                 json.dumps(card.get("mood", [])), json.dumps(card.get("people", [])), card.get("hook") or "",
                 json.dumps(card.get("sources", [])), "authored"))
            written += 1
    conn.commit()
    return written, unresolved
