"""Demo game states (no game needed), used by `app --demo` and the benchmark."""
from __future__ import annotations

from dataclasses import replace

import numpy as np

from .protocol import GameState, Mode, crc32


def demo_state(kind: str) -> tuple[Mode, GameState, np.ndarray | None]:
    base = GameState(counter=1, ui_map_id=1433, player_x=0.29, player_y=0.47,
                     subzone_hash=crc32("Lakeshire"), quests=(20, 19, 97279))
    if kind == "location":
        return Mode.LOCATION, replace(base, mode=Mode.LOCATION), None
    if kind == "npc":
        return Mode.NPC, replace(base, mode=Mode.NPC, npc_id=344), None
    if kind == "inspect":
        img = np.zeros((1080, 1920, 3), np.uint8)
        img[:, :] = (60, 90, 140)
        img[700:, :] = (70, 110, 60)
        img[480:700, 860:1060] = (150, 60, 40)  # a red-roofed building, roughly
        return Mode.INSPECT, replace(base, mode=Mode.INSPECT, cursor_x=0.5, cursor_y=0.55), img
    raise ValueError(f"unknown demo: {kind}")
