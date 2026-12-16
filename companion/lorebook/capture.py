"""Screen reading: locate the pixel strip, sample its cells, and grab Inspect crops.

The strip is read from a small corner region with `mss` (fast, a few ms per grab).
Cell size is detected from the width of the first (header) cell, so the addon's
`/lore cell 1-4` setting needs no matching config here.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterator

import numpy as np

from .protocol import CELL_COUNT, HEADER_RGB, FrameError, GameState, decode

CORNERS = ("topleft", "topright", "bottomleft", "bottomright")
MAX_CELL = 4
# Region read from the corner: wide enough for 29 cells at the largest size plus slack.
REGION_W = CELL_COUNT * MAX_CELL + 32
REGION_H = MAX_CELL + 8


def _match(img: np.ndarray, rgb: tuple[int, int, int], tol: int) -> np.ndarray:
    diff = np.abs(img[..., :3].astype(np.int16) - np.array(rgb, dtype=np.int16))
    return np.all(diff <= tol, axis=-1)


@dataclass
class StripLocation:
    x: int  # left edge of the first cell, in the searched image
    y: int  # top edge
    cell: int  # cell size in pixels


def locate_strip(img: np.ndarray, tol: int = 3) -> StripLocation | None:
    """Find the header cell in an RGB(A) image (H x W x 3/4, uint8). Returns None if absent."""
    hits = np.argwhere(_match(img, HEADER_RGB, tol))
    if hits.size == 0:
        return None
    # Candidate starts: header pixels whose left neighbour is not header-coloured.
    mask = _match(img, HEADER_RGB, tol)
    for y, x in hits:
        if x > 0 and mask[y, x - 1]:
            continue
        if y > 0 and mask[y - 1, x]:
            continue
        run = 0
        while x + run < img.shape[1] and mask[y, x + run]:
            run += 1
        height = 0
        while y + height < img.shape[0] and mask[y + height, x]:
            height += 1
        cell = min(run, height)
        if 1 <= cell <= MAX_CELL and x + cell * CELL_COUNT <= img.shape[1]:
            return StripLocation(int(x), int(y), int(cell))
    return None


def sample_bytes(img: np.ndarray, loc: StripLocation) -> bytes:
    """Read the 87 bytes from the cell centres."""
    off = loc.cell // 2
    ys = loc.y + off
    xs = loc.x + off + np.arange(CELL_COUNT) * loc.cell
    px = img[ys, xs, :3]
    return bytes(px.astype(np.uint8).reshape(-1).tolist())


def decode_image(img: np.ndarray) -> GameState:
    loc = locate_strip(img)
    if loc is None:
        raise FrameError("strip not found")
    return decode(sample_bytes(img, loc))


def corner_region(corner: str, screen_w: int, screen_h: int) -> dict:
    corner = corner.lower()
    if corner not in CORNERS:
        raise ValueError(f"corner must be one of {CORNERS}")
    left = 0 if "left" in corner else screen_w - REGION_W
    top = 0 if corner.startswith("top") else screen_h - REGION_H
    return {"left": left, "top": top, "width": REGION_W, "height": REGION_H}


class ScreenReader:
    """Polls the strip with mss. Use as an iterator of decoded states (None on read failure)."""

    def __init__(self, corner: str = "topleft", monitor: int = 1):
        import mss  # imported lazily so tests run without a display

        self._sct = mss.mss()
        self.monitor = self._sct.monitors[monitor]
        region = corner_region(corner, self.monitor["width"], self.monitor["height"])
        region["left"] += self.monitor["left"]
        region["top"] += self.monitor["top"]
        self.region = region
        self.last_error: str | None = None

    def read(self) -> GameState | None:
        shot = self._sct.grab(self.region)
        # mss returns BGRA.
        img = np.asarray(shot)[..., [2, 1, 0]]
        try:
            state = decode_image(img)
            self.last_error = None
            return state
        except FrameError as exc:
            self.last_error = str(exc)
            return None

    def __iter__(self) -> Iterator[GameState | None]:
        while True:
            yield self.read()

    def screenshot(self) -> np.ndarray:
        """Full-monitor RGB screenshot for Inspect mode."""
        shot = self._sct.grab(self.monitor)
        return np.asarray(shot)[..., [2, 1, 0]].copy()


def crop_around(img: np.ndarray, cx: float, cy: float, size: int) -> np.ndarray:
    """Square crop of `size` px centred on normalised cursor (cx, cy from top-left), clamped to the image."""
    h, w = img.shape[:2]
    size = min(size, w, h)
    x = int(round(cx * w)) - size // 2
    y = int(round(cy * h)) - size // 2
    x = max(0, min(x, w - size))
    y = max(0, min(y, h - size))
    return img[y:y + size, x:x + size]


def inspect_crops(img: np.ndarray, state: GameState, tight: int = 320, wide: int = 960) -> tuple[np.ndarray, np.ndarray]:
    """Tight crop at the cursor plus a wider context crop, as the brief's Inspect mode describes."""
    return crop_around(img, state.cursor_x, state.cursor_y, tight), crop_around(img, state.cursor_x, state.cursor_y, wide)
