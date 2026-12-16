#!/usr/bin/env python3
"""Coverage report for a built database: what has wiki lore and fact cards, per coverage zone and for
the whole Classic-era world, plus the resolution fixtures run against the real data.

    python scripts/coverage.py                 # data/lorebook.sqlite
    python scripts/coverage.py --markdown      # tables for docs/coverage.md

Exits 1 if any fixture fails against the database.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "companion"))

from lorebook.db import LoreDB  # noqa: E402
from lorebook.ingest.coverage import check_case, load_coverage  # noqa: E402

CLASSIC = ("Eastern Kingdoms", "Kalimdor")
# Classic-era dungeon and raid instance maps (Ahn'Qiraj, Naxxramas and the battlegrounds included).
CLASSIC_INSTANCES = {33, 34, 36, 43, 47, 48, 70, 90, 109, 129, 189, 209, 229, 230, 249, 289, 309, 329, 349,
                     389, 409, 429, 469, 509, 531, 533, 30, 489, 529}


def count(db: LoreDB, sql: str, *args) -> int:
    return db.conn.execute(sql, args).fetchone()[0]


def zone_row(db: LoreDB, name: str) -> dict:
    z = db.conn.execute("SELECT * FROM zones WHERE name=? ORDER BY parent_area_id IS NOT NULL, area_id LIMIT 1",
                        (name,)).fetchone()
    if z is None:
        return {"zone": name, "missing": True}
    area = z["area_id"]
    subs = [r[0] for r in db.conn.execute("SELECT area_id FROM zones WHERE parent_area_id=? AND name<>?",
                                          (area, name))]

    def have(table: str, etype: str, keys: list) -> int:
        if not keys:
            return 0
        marks = ",".join("?" * len(keys))
        return count(db, f"SELECT COUNT(DISTINCT entity_key) FROM {table} WHERE entity_type=? "
                         f"AND entity_key IN ({marks})", etype, *map(str, keys))

    etype = "dungeon" if z["instance_id"] is not None else "zone"
    npcs = [r[0] for r in db.conn.execute("SELECT npc_id FROM npcs WHERE zone_id=?", (area,))]
    return {
        "zone": name, "type": etype,
        "lore": have("lore_entries", etype, [area]) > 0, "card": have("fact_cards", etype, [area]) > 0,
        "subzones": len(subs), "sub_lore": have("lore_entries", "subzone", subs),
        "sub_cards": have("fact_cards", "subzone", subs),
        "npcs": len(npcs), "npc_lore": have("lore_entries", "npc", npcs), "npc_cards": have("fact_cards", "npc", npcs),
    }


def world(db: LoreDB) -> dict:
    marks = ",".join("?" * len(CLASSIC))
    zones = [r[0] for r in db.conn.execute(
        f"SELECT area_id FROM zones WHERE parent_area_id IS NULL AND instance_id IS NULL AND continent IN ({marks}) "
        "AND area_id IN (SELECT DISTINCT zone_id FROM npcs)", CLASSIC)]
    inst = ",".join(map(str, CLASSIC_INSTANCES))
    instances = [r[0] for r in db.conn.execute(
        f"SELECT area_id FROM zones WHERE parent_area_id IS NULL AND instance_id IN ({inst})")]
    places = zones + instances
    pm = ",".join("?" * len(places))
    subs = [r[0] for r in db.conn.execute(f"SELECT area_id FROM zones WHERE parent_area_id IN ({pm})", places)]
    npcs = count(db, f"SELECT COUNT(*) FROM npcs WHERE zone_id IN ({pm})", *places)

    def keyed(table: str, types: tuple, keys: list) -> int:
        km = ",".join("?" * len(keys))
        tm = ",".join("?" * len(types))
        return count(db, f"SELECT COUNT(DISTINCT entity_key) FROM {table} WHERE entity_type IN ({tm}) "
                         f"AND entity_key IN ({km})", *types, *map(str, keys))

    npc_lore = count(db, f"SELECT COUNT(DISTINCT l.entity_key) FROM lore_entries l JOIN npcs n "
                         f"ON l.entity_type='npc' AND n.npc_id=CAST(l.entity_key AS INTEGER) WHERE n.zone_id IN ({pm})",
                     *places)
    npc_cards = count(db, f"SELECT COUNT(DISTINCT f.entity_key) FROM fact_cards f JOIN npcs n "
                          f"ON f.entity_type='npc' AND n.npc_id=CAST(f.entity_key AS INTEGER) WHERE n.zone_id IN ({pm})",
                      *places)
    return {
        "zones": len(zones), "instances": len(instances),
        "place_lore": keyed("lore_entries", ("zone", "dungeon"), places),
        "place_cards": keyed("fact_cards", ("zone", "dungeon"), places),
        "subzones": len(subs), "sub_lore": keyed("lore_entries", ("subzone",), subs) if subs else 0,
        "sub_cards": keyed("fact_cards", ("subzone",), subs) if subs else 0,
        "npcs": npcs, "npc_lore": npc_lore, "npc_cards": npc_cards,
        "lore_entries": count(db, "SELECT COUNT(*) FROM lore_entries"),
        "wiki_entries": count(db, "SELECT COUNT(*) FROM lore_entries WHERE source_name='warcraft.wiki.gg'"),
        "fact_cards": count(db, "SELECT COUNT(*) FROM fact_cards"),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", type=Path, default=ROOT / "data" / "lorebook.sqlite")
    ap.add_argument("--coverage", type=Path, default=ROOT / "data" / "seed" / "coverage.json")
    ap.add_argument("--states", type=Path, default=ROOT / "companion" / "tests" / "fixtures" / "game_states.json")
    ap.add_argument("--markdown", action="store_true")
    args = ap.parse_args()
    db = LoreDB(args.db)

    rows = [zone_row(db, z) for z in load_coverage(args.coverage).zones]
    w = world(db)
    cases = json.loads(args.states.read_text(encoding="utf-8"))["cases"]
    failures = [(c["name"], m) for c in cases if (m := check_case(db, c))]

    yes = {True: "yes", False: "no"}
    print("| Zone | Lore | Card | Subzones (lore / cards) | NPCs (lore / cards) |")
    print("|---|---|---|---|---|")
    for r in rows:
        if r.get("missing"):
            print(f"| {r['zone']} | not in zone data | | | |")
            continue
        print(f"| {r['zone']} | {yes[r['lore']]} | {yes[r['card']]} | {r['subzones']} ({r['sub_lore']} / "
              f"{r['sub_cards']}) | {r['npcs']} ({r['npc_lore']} / {r['npc_cards']}) |")
    print()
    print("| Classic-era world | Total | With wiki or seed lore | With an authored card |")
    print("|---|---|---|---|")
    print(f"| Zones and instances | {w['zones'] + w['instances']} | {w['place_lore']} | {w['place_cards']} |")
    print(f"| Subzones | {w['subzones']} | {w['sub_lore']} | {w['sub_cards']} |")
    print(f"| NPCs | {w['npcs']} | {w['npc_lore']} | {w['npc_cards']} |")
    print()
    print(f"Lore entries: {w['lore_entries']} ({w['wiki_entries']} from the wiki). Fact card rows: {w['fact_cards']}.")
    print(f"Fixtures: {len(cases) - len(failures)} of {len(cases)} resolve against this database.")
    for name, msgs in failures:
        print(f"  FAIL {name}: {'; '.join(msgs)}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
