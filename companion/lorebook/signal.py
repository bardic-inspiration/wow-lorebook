"""How a frame's 87 bytes become coloured cells on screen, and back (the signal, format 2).

The addon draws a 7-cell *plaque* followed by 116 *data cells*:

- Plaque cells 0-2 are pure primaries. Red, green, blue marks the straight strip; red, blue,
  green marks the compass. A primary stays the strongest channel under the game's Gamma,
  Brightness and Contrast settings, so the reader finds it without matching exact colours.
- Plaque cells 3-6 are greys at the four levels 0, 85, 170 and 255. The reader measures how
  this screen shows each level and classifies every data channel against those measurements,
  so a colour curve applied after the addon draws (gamma, brightness, contrast, mild filters)
  cancels out.
- Each data channel carries one 2-bit symbol (one of the four levels); a cell carries three.
  87 bytes are 348 symbols, most significant pair first, so 116 cells.

Positions: the strip runs left to right with no gaps. The compass puts the plaque at its top and
the data cells on two rings; `compass_layout` is the source of truth and
`scripts/gen_layout.py` writes it into the addon as `Layout.lua`. See docs/spec/protocol.md.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from functools import lru_cache

from .protocol import FRAME_BYTES

LEVELS = (0, 85, 170, 255)
PLAQUE_CELLS = 7
DATA_CELLS = FRAME_BYTES * 4 // 3  # 116
SIGNAL_CELLS = PLAQUE_CELLS + DATA_CELLS  # 123
RED, GREEN, BLUE = (255, 0, 0), (0, 255, 0), (0, 0, 255)
MARKS = {"strip": (RED, GREEN, BLUE), "compass": (RED, BLUE, GREEN)}
LAYOUTS = tuple(MARKS)
STRIP_CELLS = (1, 2, 3, 4)
COMPASS_CELLS = (2, 3, 4)
# Compass rings: outer ring first, both clockwise from the top. 62 + 54 = 116.
RINGS = (62, 54)


def to_symbols(frame: bytes) -> list[int]:
    out = []
    for b in frame:
        out += [(b >> 6) & 3, (b >> 4) & 3, (b >> 2) & 3, b & 3]
    return out


def from_symbols(symbols: list[int]) -> bytes:
    if len(symbols) % 4:
        raise ValueError("symbol count must be a multiple of 4")
    return bytes((symbols[i] << 6) | (symbols[i + 1] << 4) | (symbols[i + 2] << 2) | symbols[i + 3]
                 for i in range(0, len(symbols), 4))


def signal_colours(frame: bytes, layout: str = "strip") -> list[tuple[int, int, int]]:
    """The 123 cell colours, plaque first, exactly as the addon sets them."""
    if len(frame) != FRAME_BYTES:
        raise ValueError(f"expected {FRAME_BYTES} bytes")
    cells = list(MARKS[layout]) + [(v, v, v) for v in LEVELS]
    s = to_symbols(frame)
    cells += [(LEVELS[s[i]], LEVELS[s[i + 1]], LEVELS[s[i + 2]]) for i in range(0, len(s), 3)]
    return cells


@dataclass(frozen=True)
class Layout:
    """Cell positions in physical pixels, from the top-left of the drawn area."""
    name: str
    cell: int
    width: int
    height: int
    cells: tuple[tuple[int, int], ...]  # SIGNAL_CELLS entries, plaque first
    centre: tuple[float, float] = (0.0, 0.0)  # compass centre (art only)
    face_radius: float = 0.0  # free radius inside the inner ring (art only)

    @property
    def plaque(self) -> tuple[int, int]:
        return self.cells[0]


def strip_layout(cell: int) -> Layout:
    if cell not in STRIP_CELLS:
        raise ValueError(f"strip cell size must be one of {STRIP_CELLS}")
    return Layout("strip", cell, SIGNAL_CELLS * cell, cell,
                  tuple((i * cell, 0) for i in range(SIGNAL_CELLS)))


def _overlaps(cells: list[tuple[int, int]], cell: int) -> bool:
    for i, (x1, y1) in enumerate(cells):
        for x2, y2 in cells[i + 1:]:
            if abs(x1 - x2) < cell + 1 and abs(y1 - y2) < cell + 1:  # keep at least 1 px apart
                return True
    return False


@lru_cache(maxsize=None)
def compass_layout(cell: int) -> Layout:
    """Plaque centred above two rings of data cells (a jewelled bezel). Integer positions only,
    so the addon reads them from a table rather than recomputing trigonometry."""
    if cell not in COMPASS_CELLS:
        raise ValueError(f"compass cell size must be one of {COMPASS_CELLS}")
    pitch = cell + 1  # 1 px of bezel between gems
    radii = [n * pitch / (2 * math.pi) for n in RINGS]
    margin = cell + 2
    while True:
        r_out = radii[0]
        size = int(math.ceil(2 * (r_out + cell))) + 2 * margin
        plaque_y = 1
        top = plaque_y + cell + 3  # bezel starts below the plaque
        cx = size / 2
        cy = top + size / 2
        ring_cells: list[tuple[int, int]] = []
        for n, r in zip(RINGS, radii):
            for k in range(n):
                a = 2 * math.pi * (k + 0.5) / n
                x = math.floor(cx + r * math.sin(a) - cell / 2 + 0.5)
                y = math.floor(cy - r * math.cos(a) - cell / 2 + 0.5)
                ring_cells.append((x, y))
        if not _overlaps(ring_cells, cell) and radii[0] - radii[1] >= pitch + 1:
            break
        radii = [radii[0] + 0.25, radii[1]] if radii[0] - radii[1] < pitch + 1 else [r + 0.25 for r in radii]
    px0 = (size - PLAQUE_CELLS * cell) // 2
    plaque = [(px0 + i * cell, plaque_y) for i in range(PLAQUE_CELLS)]
    height = top + size
    return Layout("compass", cell, size, height, tuple(plaque + ring_cells), (cx, cy),
                  radii[1] - cell - 1.5)


def layout(name: str, cell: int) -> Layout:
    return strip_layout(cell) if name == "strip" else compass_layout(cell)


def data_offsets(lay: Layout) -> list[tuple[int, int]]:
    """Every cell's top-left relative to the first plaque cell (where the reader finds it)."""
    px, py = lay.plaque
    return [(x - px, y - py) for x, y in lay.cells]
