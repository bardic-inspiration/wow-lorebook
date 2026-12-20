"""Demo game states (no game needed), used by `app --demo` and the benchmark: Stranglethorn Vale,
the lore library's pilot zone."""
from __future__ import annotations

from dataclasses import replace

import numpy as np

from .protocol import GameState, Mode, crc32, hover_hash

STV_MAP = 1434  # Stranglethorn Vale's uiMapID


def demo_state(kind: str) -> tuple[Mode, GameState, np.ndarray | None]:
    base = GameState(counter=1, ui_map_id=STV_MAP, player_x=0.355, player_y=0.105,
                     subzone_hash=crc32("Nesingwary's Expedition"))
    if kind == "location":
        return Mode.LOCATION, replace(base, mode=Mode.LOCATION), None
    if kind == "npc":
        return Mode.NPC, replace(base, mode=Mode.NPC, npc_id=715), None  # Hemet Nesingwary
    if kind == "inspect":
        # The cursor on a Kingsblood herb: named by its tooltip, so no model call.
        return Mode.INSPECT, replace(base, mode=Mode.INSPECT, hover_hash=hover_hash("Kingsblood"),
                                     cursor_x=0.5, cursor_y=0.55), None
    if kind == "look":
        # Scenery with no tooltip: the model looks at the crops and names what it sees.
        img = np.zeros((1080, 1920, 3), np.uint8)
        img[:, :] = (40, 90, 50)
        img[700:, :] = (60, 70, 40)
        img[420:720, 840:1080] = (120, 115, 100)  # a grey stone ruin, roughly
        return Mode.INSPECT, replace(base, mode=Mode.INSPECT, cursor_x=0.5, cursor_y=0.5), img
    raise ValueError(f"unknown demo: {kind}")
