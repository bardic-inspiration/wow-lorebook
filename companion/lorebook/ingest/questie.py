"""Load the JSON Lines produced by scripts/export_questie.lua into SQLite.

Source: QuestieDB's Forever export (Questie project, GPL-3.0). Coordinates are map percentages
(0-100) in Forever's map frames, keyed by AreaID.
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Iterator

from ..protocol import crc32

MAX_POINTS = 40  # spawn points kept per entity/objective in coords_json


def idx(row: Any, i: int) -> Any:
    """Field i (1-based) of an exported Lua table (JSON object with string keys)."""
    if isinstance(row, dict):
        return row.get(str(i))
    return None


def lst(t: Any) -> list:
    """Dense Lua list -> Python list (nil holes dropped)."""
    if not isinstance(t, dict):
        return []
    keys = sorted((int(k) for k in t if k.lstrip("-").isdigit()))
    return [t[str(k)] for k in keys]


def spawns(t: Any, limit: int = MAX_POINTS) -> dict[str, list[list[float]]]:
    """{zone: {1: {1: x, 2: y}, ...}} -> {"zone": [[x, y], ...]} (sentinels with x < 0 dropped)."""
    out: dict[str, list[list[float]]] = {}
    if not isinstance(t, dict):
        return out
    for zone, points in t.items():
        pts = []
        for p in lst(points):
            x, y = idx(p, 1), idx(p, 2)
            if isinstance(x, (int, float)) and isinstance(y, (int, float)) and x >= 0 and y >= 0:
                pts.append([round(x, 2), round(y, 2)])
        if pts:
            out[str(zone)] = pts[:limit]
    return out


def merge_spawns(*maps: dict[str, list]) -> dict[str, list]:
    out: dict[str, list] = {}
    for m in maps:
        for z, pts in m.items():
            out.setdefault(z, [])
            room = MAX_POINTS - len(out[z])
            if room > 0:
                out[z].extend(pts[:room])
    return out


def read_jsonl(path: Path) -> Iterator[tuple[int, dict]]:
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                obj = json.loads(line)
                yield obj["id"], obj["row"]


FACTIONS = {"A": "Alliance", "H": "Horde", "AH": "Alliance and Horde", "HA": "Alliance and Horde"}


def ingest_entities(conn: sqlite3.Connection, build_dir: Path, game_text: bool = True) -> dict[str, int]:
    """Load quests, NPCs, items and objects. With game_text False (public builds, D-29) the quest log's
    own words are left out: no objective summary, and objective labels made from names ("Slay X")."""
    build_dir = Path(build_dir)
    npcs = dict(read_jsonl(build_dir / "npc.jsonl"))
    items = dict(read_jsonl(build_dir / "item.jsonl"))
    objects = dict(read_jsonl(build_dir / "object.jsonl"))
    quests = dict(read_jsonl(build_dir / "quest.jsonl"))

    conn.executemany("INSERT OR REPLACE INTO items(item_id, name) VALUES (?, ?)",
                     [(i, idx(r, 1)) for i, r in items.items() if idx(r, 1)])
    conn.executemany(
        "INSERT OR REPLACE INTO objects(object_id, name, zone_id, spawns_json) VALUES (?, ?, ?, ?)",
        [(i, idx(r, 1), idx(r, 5), json.dumps(spawns(idx(r, 4)))) for i, r in objects.items() if idx(r, 1)])

    npc_rows = []
    for i, r in npcs.items():
        name = idx(r, 1)
        if not name:
            continue
        npc_rows.append((
            i, name, idx(r, 14), FACTIONS.get(idx(r, 13) or "", "Hostile"), idx(r, 12), idx(r, 9),
            idx(r, 4), idx(r, 5), idx(r, 6), json.dumps(spawns(idx(r, 7))),
            json.dumps(lst(idx(r, 10))), json.dumps(lst(idx(r, 11))),
        ))
    conn.executemany(
        "INSERT OR REPLACE INTO npcs(npc_id, name, subname, faction, faction_template, zone_id, min_level, "
        "max_level, rank, spawns_json, quest_starts_json, quest_ends_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        npc_rows)

    def npc_name(nid: int) -> str:
        return idx(npcs.get(nid), 1) or f"NPC {nid}"

    def npc_spawns(nid: int) -> dict:
        return spawns(idx(npcs.get(nid), 7))

    def obj_name(oid: int) -> str:
        return idx(objects.get(oid), 1) or f"object {oid}"

    def obj_spawns(oid: int) -> dict:
        return spawns(idx(objects.get(oid), 4))

    def item_sources(iid: int) -> dict:
        item = items.get(iid)
        maps = [npc_spawns(n) for n in lst(idx(item, 2))[:8]]
        maps += [obj_spawns(o) for o in lst(idx(item, 3))[:8]]
        return merge_spawns(*maps)

    quest_rows = []
    for qid, r in quests.items():
        title = idx(r, 1)
        if not title:
            continue
        started, finished = idx(r, 2), idx(r, 3)
        start_npcs, start_objs = lst(idx(started, 1)), lst(idx(started, 2))
        end_npcs, end_objs = lst(idx(finished, 1)), lst(idx(finished, 2))
        coords: dict[str, Any] = {
            "start": merge_spawns(*[npc_spawns(n) for n in start_npcs], *[obj_spawns(o) for o in start_objs]),
            "end": merge_spawns(*[npc_spawns(n) for n in end_npcs], *[obj_spawns(o) for o in end_objs]),
            "objectives": [],
        }
        lines: list[str] = []
        obj = idx(r, 10)
        for entry in lst(idx(obj, 1)):  # creatures
            nid, text = idx(entry, 1), idx(entry, 2) if game_text else None
            label = text or f"Slay {npc_name(nid)}"
            lines.append(label)
            coords["objectives"].append({"type": "npc", "id": nid, "name": npc_name(nid), "text": label,
                                         "spawns": npc_spawns(nid)})
        for entry in lst(idx(obj, 2)):  # objects
            oid, text = idx(entry, 1), idx(entry, 2) if game_text else None
            label = text or f"Use {obj_name(oid)}"
            lines.append(label)
            coords["objectives"].append({"type": "object", "id": oid, "name": obj_name(oid), "text": label,
                                         "spawns": obj_spawns(oid)})
        for entry in lst(idx(obj, 3)):  # items
            iid, text = idx(entry, 1), idx(entry, 2) if game_text else None
            iname = idx(items.get(iid), 1) or f"item {iid}"
            label = text or f"Obtain {iname}"
            lines.append(label)
            coords["objectives"].append({"type": "item", "id": iid, "name": iname, "text": label,
                                         "spawns": item_sources(iid)})
        rep = idx(obj, 4)
        if isinstance(rep, dict):
            lines.append(f"Reach reputation {idx(rep, 2)} with faction {idx(rep, 1)}")
        for entry in lst(idx(obj, 5)):  # kill credit
            base, text = idx(entry, 2), idx(entry, 3) if game_text else None
            label = text or f"Slay {npc_name(base)}"
            lines.append(label)
            ids = lst(idx(entry, 1))
            coords["objectives"].append({"type": "npc", "id": base, "name": npc_name(base), "text": label,
                                         "spawns": merge_spawns(*[npc_spawns(n) for n in ids[:8]])})
        trigger = idx(r, 9)
        if isinstance(trigger, dict):
            text = idx(trigger, 1) if game_text else None
            lines.append(text or "Explore the area")
            coords["objectives"].append({"type": "area", "text": text or "Explore the area",
                                         "spawns": spawns(idx(trigger, 2))})
        objectives_text = " ".join(t for t in lst(idx(r, 8)) if isinstance(t, str)) if game_text else None
        zone = idx(r, 17)
        quest_rows.append((
            qid, title, start_npcs[0] if start_npcs else None, start_objs[0] if start_objs else None,
            end_npcs[0] if end_npcs else None, objectives_text, "\n".join(lines), json.dumps(coords),
            zone if isinstance(zone, int) and zone > 0 else None, idx(r, 4), idx(r, 5), idx(r, 6),
        ))
    conn.executemany(
        "INSERT OR REPLACE INTO quests(quest_id, title, giver_npc_id, giver_object_id, finisher_npc_id, text, "
        "objectives, coords_json, zone_area_id, min_level, quest_level, races_mask) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        quest_rows)
    conn.commit()
    return {"quests": len(quest_rows), "npcs": len(npc_rows), "items": len(items), "objects": len(objects)}


CONTINENT_KEYS = {"0": "Eastern Kingdoms", "1": "Kalimdor", "530": "Outland", "571": "Northrend", "947": "Azeroth"}


def ingest_zones(conn: sqlite3.Connection, zones_json: Path) -> int:
    z = json.loads(Path(zones_json).read_text(encoding="utf-8"))
    to_ui = {**(z.get("areaIdToUiMapId") or {}), **(z.get("areaIdToUiMapIdOverride") or {})}
    parents = {**(z.get("subZoneToParentZone") or {}), **(z.get("subZoneToParentZoneOverride") or {})}
    inst_to_area = {str(k): v for k, v in (z.get("instanceIdToAreaId") or {}).items()}
    area_to_inst = {str(v): int(k) for k, v in inst_to_area.items()}

    rows: dict[int, tuple] = {}
    for group, names in (z.get("zoneLookup") or {}).items():
        continent = CONTINENT_KEYS.get(group)
        instance_id = None if continent else (int(group) if group.isdigit() else None)
        for area, name in names.items():
            if not isinstance(name, str) or not area.lstrip("-").isdigit():
                continue
            a = int(area)
            if continent:
                parent = parents.get(area)
                inst = area_to_inst.get(area)
            else:
                inst_area = inst_to_area.get(group)
                parent = inst_area if inst_area and inst_area != a else parents.get(area)
                inst = instance_id
            ui = to_ui.get(area)
            if ui is None and parent is not None:
                ui = to_ui.get(str(parent))
            row = (a, name, parent if parent != a else None, ui, inst,
                   continent or "Instances", crc32(name))
            # Prefer the first, richest record for an area.
            if a not in rows or (rows[a][3] is None and ui is not None):
                rows[a] = row
    conn.executemany(
        "INSERT OR REPLACE INTO zones(area_id, name, parent_area_id, ui_map_id, instance_id, continent, name_crc32) "
        "VALUES (?,?,?,?,?,?,?)", list(rows.values()))
    conn.commit()
    return len(rows)
