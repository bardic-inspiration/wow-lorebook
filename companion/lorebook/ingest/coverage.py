"""The coverage list (data/seed/coverage.json): which zones get wiki lore, plus in-game subzones that
Questie's zone data lacks. Adding a zone to the lorebook is one entry in that file."""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from .seed import add_synthetic_subzone


@dataclass
class Coverage:
    zones: list[str]
    extra_subzones: dict[str, list[str]] = field(default_factory=dict)
    max_npcs: int = 40


def load_coverage(path: Path, sets: list[str] | None = None) -> Coverage:
    """Read the coverage list, keeping only zones in `sets` (all zones when None)."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    zones = [z["name"] for z in data["zones"] if sets is None or z.get("set") in sets]
    return Coverage(list(dict.fromkeys(zones)), data.get("extra_subzones", {}), int(data.get("max_npcs", 40)))


def add_extra_subzones(conn: sqlite3.Connection, extra: dict[str, list[str]]) -> tuple[int, list[str]]:
    """Add each listed subzone that the zone data lacks as a synthetic subzone of its zone.
    Returns (rows added, parents that are not in the database)."""
    added, missing = 0, []
    for parent, names in extra.items():
        if not conn.execute("SELECT 1 FROM zones WHERE name=?", (parent,)).fetchone():
            missing.append(parent)
            continue
        for name in names:
            exists = conn.execute(
                "SELECT 1 FROM zones z JOIN zones p ON p.area_id=z.parent_area_id WHERE z.name=? AND p.name=?",
                (name, parent)).fetchone()
            if not exists and add_synthetic_subzone(conn, name, parent) is not None:
                added += 1
    conn.commit()
    return added, missing


def resolve_case(db, case: dict) -> dict:
    """Resolve one fixture game state (companion/tests/fixtures/game_states.json) the way the
    companion does at play time. Returns {"zone", "subzone", "npc"} names ("" when unresolved)."""
    from ..context import resolve_place
    from ..protocol import Flag, GameState, crc32

    flags = Flag.IN_INSTANCE if case.get("in_instance") else 0
    sub = case.get("subzone") or ""
    state = GameState(ui_map_id=case.get("ui_map_id", 0), instance_id=case.get("instance_id", 0),
                      subzone_hash=crc32(sub) if sub else 0, npc_id=case.get("npc_id", 0), flags=flags)
    place = resolve_place(db, state)
    npc = db.npc(state.npc_id) if state.npc_id else None
    subzone = place.subzone_name if place.subzone_area is not None else ""
    return {"zone": place.zone_name, "subzone": subzone, "npc": npc["name"] if npc else ""}


def check_case(db, case: dict) -> list[str]:
    """Mismatches between a fixture's expectation and what resolves (empty when it passes)."""
    got = resolve_case(db, case)
    return [f"{k}: expected {v!r}, got {got[k]!r}" for k, v in case["expect"].items() if got.get(k) != v]
