"""Screen reading: find the addon's signal (strip or compass), read its cells, grab Inspect crops.

The reader looks for the plaque's three primaries anywhere on the monitor, then reads only the
small box around the signal (a few ms per grab with `mss`). It measures the plaque's four greys
and classifies each data channel against them, so the game's Gamma, Brightness and Contrast
settings need no matching setup here. Cell size and layout come from the plaque, so the addon's
`/lore cell` and `/lore style` settings need no config either. See signal.py.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Iterator

import numpy as np

from .protocol import FRAME_BYTES, FrameError, GameState, decode
from .signal import (COMPASS_CELLS, DATA_CELLS, LEVELS, MARKS, STRIP_CELLS, PLAQUE_CELLS, Layout, data_offsets, from_symbols, layout)

CORNERS = ("topleft", "topright", "bottomleft", "bottomright")
MAX_CELL = 4
DOMINANCE = 60  # a primary's channel must beat the other two by this much
MIN_LEVEL_GAP = 16  # neighbouring calibration greys must differ by this much on every channel
# Region read from a corner on the first look: wide enough for the strip at the largest size.
REGION_W = PLAQUE_CELLS * MAX_CELL + DATA_CELLS * MAX_CELL + 32
REGION_H = 160


@dataclass
class StripLocation:
    """Where a signal was found: the first plaque cell's top-left in the searched image."""
    x: int
    y: int
    cell: int
    layout: str = "strip"

    @property
    def geometry(self) -> Layout:
        return layout(self.layout, self.cell)

    def bounds(self) -> tuple[int, int, int, int]:
        """(left, top, right, bottom) of every cell, in the searched image's coordinates."""
        offs = data_offsets(self.geometry)
        xs = [self.x + dx for dx, _ in offs]
        ys = [self.y + dy for _, dy in offs]
        return min(xs), min(ys), max(xs) + self.cell, max(ys) + self.cell


@dataclass
class SignalInfo:
    """Diagnostics for the last read: what was found and how much colour margin was left."""
    layout: str = ""
    cell: int = 0
    x: int = 0  # plaque position on the monitor
    y: int = 0
    levels: tuple[tuple[int, int, int], ...] = field(default_factory=tuple)  # measured greys
    margin: float = 0.0  # 1.0 = every channel exactly on a level; below ~0.3 is getting close

    def describe(self) -> str:
        lv = " ".join("/".join(str(c) for c in g) for g in self.levels)
        return (f"{self.layout} at {self.x},{self.y} cell {self.cell}px; greys read as {lv}; "
                f"colour margin {self.margin:.0%}")


def _dominant(img: np.ndarray, ch: int) -> np.ndarray:
    a = img[..., :3].astype(np.int16)
    others = [c for c in range(3) if c != ch]
    return a[..., ch] - np.maximum(a[..., others[0]], a[..., others[1]]) >= DOMINANCE


def locate_strip(img: np.ndarray, tol: int = 0) -> StripLocation | None:
    """Find the plaque in an RGB(A) image (H x W x 3/4, uint8). Returns None if absent.

    `tol` is kept for compatibility and ignored: the plaque is found by dominant channel."""
    del tol
    rgb = img[..., :3]
    h, w = rgb.shape[:2]
    red = _dominant(rgb, 0)
    ys, xs = np.nonzero(red)
    found: list[StripLocation] = []
    if ys.size:
        px = rgb.astype(np.int16)

        def at(dx: int) -> np.ndarray | None:
            ok = xs + dx < w
            out = np.zeros((xs.size, 3), np.int16)
            out[ok] = px[ys[ok], xs[ok] + dx]
            return out

        def dom(v: np.ndarray, ch: int) -> np.ndarray:
            o = [c for c in range(3) if c != ch]
            return v[:, ch] - np.maximum(v[:, o[0]], v[:, o[1]]) >= DOMINANCE

        for cell in range(1, MAX_CELL + 1):
            c1, c2, c3, c6 = at(cell), at(2 * cell), at(3 * cell), at(6 * cell)
            base = (c3.max(axis=1) < 128) & (c6.min(axis=1) > 128)  # level 0 and level 3 greys
            for name, (_, m1, m2) in MARKS.items():
                if cell not in (STRIP_CELLS if name == "strip" else COMPASS_CELLS):
                    continue
                ch1, ch2 = (1 if m1[1] else 2), (1 if m2[1] else 2)
                idx = np.nonzero(base & dom(c1, ch1) & dom(c2, ch2))[0][:2000]
                for i in idx:
                    y, x = int(ys[i]), int(xs[i])
                    run = 0
                    while x + run < w and red[y, x + run]:
                        run += 1
                    height = 0
                    while y + height < h and red[y + height, x]:
                        height += 1
                    if run != cell or height < cell:
                        continue
                    loc = StripLocation(x, y, cell, name)
                    left_, top_, right_, bottom_ = loc.bounds()
                    if left_ < 0 or top_ < 0 or right_ > w or bottom_ > h:
                        continue
                    found.append(loc)
    if not found:
        return None
    # Best: one that decodes; then one whose greys calibrate; else the first, for a useful error.
    calibrated = []
    for loc in found:
        try:
            frame, _ = read_symbols(img, loc)
        except FrameError:
            continue
        try:
            decode(frame)
            return loc
        except FrameError:
            calibrated.append(loc)
    return (calibrated or found)[0]


def _centres(img: np.ndarray, loc: StripLocation) -> np.ndarray:
    """RGB at every cell's centre pixel, plaque first (SIGNAL_CELLS x 3, int16)."""
    off = loc.cell // 2
    offs = np.array(data_offsets(loc.geometry))
    xs = loc.x + offs[:, 0] + off
    ys = loc.y + offs[:, 1] + off
    return img[ys, xs, :3].astype(np.int16)


def _calibrate(img: np.ndarray, loc: StripLocation, px: np.ndarray | None = None) -> np.ndarray:
    """Measured grey levels, 4 x 3 (level x channel). Raises FrameError if unusable."""
    px = _centres(img, loc) if px is None else px
    greys = px[3:PLAQUE_CELLS]
    gaps = np.diff(greys, axis=0)
    if (gaps < MIN_LEVEL_GAP).any():
        raise FrameError("calibration greys unreadable: colours too distorted or signal covered "
                         f"(read {greys.tolist()})")
    return greys


def read_symbols(img: np.ndarray, loc: StripLocation) -> tuple[bytes, SignalInfo]:
    px = _centres(img, loc)
    greys = _calibrate(img, loc, px)
    data = px[PLAQUE_CELLS:]  # DATA_CELLS x 3
    thresholds = (greys[:-1] + greys[1:]) / 2  # 3 x 3 (between level k and k+1, per channel)
    symbols = (data[:, :, None] > thresholds.T[None, :, :]).sum(axis=2)  # DATA_CELLS x 3
    # Margin: distance to the nearest threshold, relative to half the gap around it.
    half = np.diff(greys, axis=0).T / 2  # 3 channels x 3 gaps
    dist = np.abs(data[:, :, None] - thresholds.T[None, :, :]) / half[None, :, :]
    margin = float(min(1.0, dist.min())) if dist.size else 0.0
    frame = from_symbols(symbols.reshape(-1).tolist())
    info = SignalInfo(loc.layout, loc.cell, loc.x, loc.y,
                      tuple(tuple(int(v) for v in g) for g in greys), margin)
    return frame, info


def sample_bytes(img: np.ndarray, loc: StripLocation) -> bytes:
    """Read the 87 frame bytes."""
    frame, _ = read_symbols(img, loc)
    assert len(frame) == FRAME_BYTES
    return frame


def decode_image(img: np.ndarray) -> GameState:
    loc = locate_strip(img)
    if loc is None:
        raise FrameError("signal not found")
    return decode(sample_bytes(img, loc))


def corner_region(corner: str, screen_w: int, screen_h: int) -> dict:
    corner = corner.lower()
    if corner not in CORNERS:
        raise ValueError(f"corner must be one of {CORNERS}")
    w, h = min(REGION_W, screen_w), min(REGION_H, screen_h)
    left = 0 if "left" in corner else screen_w - w
    top = 0 if corner.startswith("top") else screen_h - h
    return {"left": left, "top": top, "width": w, "height": h}


class ScreenReader:
    """Reads the signal with mss. Use as an iterator of decoded states (None on read failure).

    The first look is the configured corner, then the whole monitor; once found, only a small
    box around the signal is grabbed. After a few failed reads it searches the monitor again
    (at most every 2 seconds), so moving the compass or switching style needs no restart."""

    SEARCH_AFTER = 5  # failed reads before searching the monitor again
    SEARCH_EVERY = 2.0  # seconds between monitor-wide searches

    def __init__(self, corner: str = "topleft", monitor: int = 1):
        import mss  # imported lazily so tests run without a display

        self._sct = mss.mss()
        self.monitor = self._sct.monitors[monitor]
        region = corner_region(corner, self.monitor["width"], self.monitor["height"])
        region["left"] += self.monitor["left"]
        region["top"] += self.monitor["top"]
        self.region = region
        self.last_error: str | None = None
        self.info: SignalInfo | None = None
        self._box: dict | None = None  # small grab box once found
        self._fails = 0
        self._last_search = -1e9
        self._first = True

    def _grab(self, box: dict) -> np.ndarray:
        return np.asarray(self._sct.grab(box))[..., [2, 1, 0]]  # mss returns BGRA

    def _search(self, box: dict) -> np.ndarray | None:
        img = self._grab(box)
        loc = locate_strip(img)
        if loc is None:
            return None
        l, t, r, b = loc.bounds()
        pad = 4
        self._box = {"left": box["left"] + max(0, l - pad), "top": box["top"] + max(0, t - pad),
                     "width": (r - l) + 2 * pad, "height": (b - t) + 2 * pad}
        return img

    def _read_box(self) -> GameState:
        img = self._grab(self._box)
        loc = locate_strip(img)
        if loc is None:
            raise FrameError("signal not found")
        frame, info = read_symbols(img, loc)
        info.x += self._box["left"] - self.monitor["left"]
        info.y += self._box["top"] - self.monitor["top"]
        state = decode(frame)
        self.info = info
        return state

    def read(self) -> GameState | None:
        try:
            if self._box is None or self._fails >= self.SEARCH_AFTER:
                now = time.monotonic()
                if self._box is None or now - self._last_search >= self.SEARCH_EVERY:
                    self._last_search = now
                    found = self._search(self.region) if self._first else None
                    self._first = False
                    if found is None:
                        found = self._search(self.monitor)
                    if found is None:
                        self._box = None
                        raise FrameError("signal not found on this monitor")
                    self._fails = 0
            state = self._read_box()
            self._fails = 0
            self.last_error = None
            return state
        except FrameError as exc:
            self._fails += 1
            self.last_error = str(exc)
            return None

    def __iter__(self) -> Iterator[GameState | None]:
        while True:
            yield self.read()

    def snapshot(self) -> np.ndarray:
        """RGB of the box being read (or the first search area), for diagnostics."""
        return self._grab(self._box or self.region).copy()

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


__all__ = ["CORNERS", "LEVELS", "ScreenReader", "SignalInfo", "StripLocation", "corner_region",
           "crop_around", "decode_image", "inspect_crops", "locate_strip", "read_symbols", "sample_bytes"]
