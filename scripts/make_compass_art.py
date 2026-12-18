#!/usr/bin/env python3
"""Draw the compass art (our own, no Blizzard textures) and the signal mockups.

    python scripts/make_compass_art.py            # addon/WoWLorebook/Art/*.tga
    python scripts/make_compass_art.py --mockups  # also docs/mockups/*.png

The face is drawn for each gem size from the same layout the addon and reader use
(companion/lorebook/signal.py), so the sockets sit exactly under the gems. The look follows the
dark narration panel (docs/ui-design.md): near-black face, black outer line, bronze bezel, gold
north. Needs Pillow.
"""
from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "companion"))

from lorebook.protocol import GameState, Mode, crc32, encode  # noqa: E402
from lorebook.signal import COMPASS_CELLS, compass_layout, signal_colours, strip_layout  # noqa: E402

ART = ROOT / "addon" / "WoWLorebook" / "Art"
MOCKUPS = ROOT / "docs" / "mockups"
FONT = ROOT / "companion" / "lorebook" / "ui" / "fonts" / "Cinzel.ttf"
CANVAS = {2: 128, 3: 128, 4: 256}
SS = 4  # supersampling for smooth edges

GOLD = (255, 209, 0, 255)
BRONZE_DARK = (74, 50, 26, 255)
BRONZE = (138, 104, 56, 255)
BRONZE_LIGHT = (196, 160, 96, 255)
SOCKET = (16, 11, 6, 255)
FACE = (13, 11, 9, 220)  # ~86% opacity
BLACK = (0, 0, 0, 255)


def _ring(d: ImageDraw.ImageDraw, cx: float, cy: float, r: float, fill=None, outline=None, width: int = 1):
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=fill, outline=outline, width=width)


def face(cell: int) -> Image.Image:
    lay = compass_layout(cell)
    w, h = lay.width, lay.height
    big = Image.new("RGBA", (w * SS, h * SS), (0, 0, 0, 0))
    d = ImageDraw.Draw(big)
    cx, cy = (lay.centre[0]) * SS, (lay.centre[1]) * SS
    ring = lay.cells[7:]
    radii = [math.hypot(x + cell / 2 - lay.centre[0], y + cell / 2 - lay.centre[1]) for x, y in ring]
    r_out, r_in = max(radii), min(radii)
    outer = (r_out + cell / 2 + 2.5) * SS
    inner = (r_in - cell / 2 - 2.0) * SS
    # Bail: a bronze bar holding the plaque, joined to the bezel.
    px0, py0 = lay.cells[0]
    px1 = lay.cells[6][0] + cell
    d.rounded_rectangle([(px0 - 3) * SS, (py0 - 1) * SS, (px1 + 3) * SS, (py0 + cell + 1) * SS + (cy - outer) // 2 + SS],
                        radius=2 * SS, fill=BRONZE_DARK, outline=BLACK, width=SS)
    d.rectangle([(px0 - 1) * SS, py0 * SS - SS // 2, px1 * SS + SS, (py0 + cell) * SS + SS // 2], fill=SOCKET)
    # Bezel: black edge, bronze band with a lighter rim, gold inner line.
    _ring(d, cx, cy, outer + SS, fill=BLACK)
    _ring(d, cx, cy, outer, fill=BRONZE_DARK)
    _ring(d, cx, cy, outer - SS, fill=BRONZE)
    _ring(d, cx, cy, (r_out + r_in) / 2 * SS, outline=BRONZE_LIGHT, width=SS // 2)
    _ring(d, cx, cy, inner + SS, fill=BRONZE_DARK)
    _ring(d, cx, cy, inner, fill=FACE)
    _ring(d, cx, cy, inner - SS // 2, outline=(*GOLD[:3], 140), width=max(1, SS // 2))
    # Sockets under the gems.
    for x, y in ring:
        d.rounded_rectangle([x * SS - SS // 2, y * SS - SS // 2, (x + cell) * SS + SS // 2, (y + cell) * SS + SS // 2],
                            radius=SS // 2, fill=SOCKET)
    # Ticks every 45 degrees inside the face, longer at the cardinals.
    for k in range(8):
        a = k * math.pi / 4
        long = k % 2 == 0
        r1 = inner - SS * (1.5 if long else 1)
        r2 = inner - SS * (5 if long else 3)
        col = GOLD if k == 0 else (*BRONZE_LIGHT[:3], 220)
        d.line([cx + r1 * math.sin(a), cy - r1 * math.cos(a), cx + r2 * math.sin(a), cy - r2 * math.cos(a)],
               fill=col, width=SS if long else max(1, SS * 2 // 3))
    # Cardinal letters, N in gold.
    size = max(7, int(inner / SS * 0.32)) * SS
    try:
        font = ImageFont.truetype(str(FONT), size)
    except OSError:
        font = ImageFont.load_default()
    for k, letter in enumerate("NESW"):
        a = k * math.pi / 2
        r = inner - SS * 5 - size * 0.62
        col = GOLD if letter == "N" else (*BRONZE_LIGHT[:3], 230)
        d.text((cx + r * math.sin(a), cy - r * math.cos(a)), letter, fill=col, font=font, anchor="mm",
               stroke_width=max(1, SS // 2), stroke_fill=BLACK)
    img = big.resize((w, h), Image.LANCZOS)
    canvas = Image.new("RGBA", (CANVAS[cell], CANVAS[cell]), (0, 0, 0, 0))
    canvas.paste(img, (0, 0))
    return canvas


def needle(size: int = 64) -> Image.Image:
    big = Image.new("RGBA", (size * SS, size * SS), (0, 0, 0, 0))
    d = ImageDraw.Draw(big)
    c = size * SS / 2
    L, W = c * 0.78, c * 0.16
    d.polygon([(c, c - L), (c + W, c), (c - W, c)], fill=GOLD, outline=BLACK)
    d.polygon([(c, c + L * 0.7), (c + W, c), (c - W, c)], fill=(150, 150, 160, 255), outline=BLACK)
    d.line([(c, c - L), (c, c)], fill=(255, 240, 160, 255), width=SS)
    _ring(d, c, c, W * 0.6, fill=BRONZE_LIGHT, outline=BLACK, width=SS)
    return big.resize((size, size), Image.LANCZOS)


def write_art() -> None:
    ART.mkdir(parents=True, exist_ok=True)
    for cell in COMPASS_CELLS:
        face(cell).save(ART / f"CompassFace{cell}.tga")
    needle().save(ART / "CompassNeedle.tga")
    print(f"wrote {ART.relative_to(ROOT)}/CompassFace2-4.tga, CompassNeedle.tga")


# ---- mockups ------------------------------------------------------------------------------------

SAMPLE = GameState(counter=3, mode=Mode.LOCATION, ui_map_id=1433, player_x=0.312, player_y=0.654,
                   subzone_hash=crc32("Lakeshire"), npc_id=344, cursor_x=0.5, cursor_y=0.4,
                   quests=(20, 19, 97279, 125, 126), flags=0)


def compass_render(cell: int, facing: float = 0.6, gems: bool = True) -> Image.Image:
    """What the addon draws, at screen pixels."""
    lay = compass_layout(cell)
    img = face(cell).crop((0, 0, lay.width, lay.height))
    n = needle().resize((int(lay.face_radius * 2),) * 2, Image.LANCZOS).rotate(math.degrees(facing), Image.BICUBIC)
    img.alpha_composite(n, (int(lay.centre[0] - n.width / 2), int(lay.centre[1] - n.height / 2)))
    if gems:
        d = ImageDraw.Draw(img)
        for (x, y), rgb in zip(lay.cells, signal_colours(encode(SAMPLE), "compass")):
            d.rectangle([x, y, x + cell - 1, y + cell - 1], fill=(*rgb, 255))
    return img


def backdrop(w: int, h: int) -> Image.Image:
    """A dusky stand-in for the game world (sky to hills)."""
    img = Image.new("RGBA", (w, h))
    d = ImageDraw.Draw(img)
    for y in range(h):
        t = y / h
        d.line([(0, y), (w, y)], fill=(int(60 + 40 * t), int(80 + 30 * t), int(110 - 50 * t), 255))
    d.polygon([(0, h), (0, int(h * 0.7)), (w * 0.3, int(h * 0.55)), (w * 0.7, int(h * 0.72)), (w, int(h * 0.6)), (w, h)],
              fill=(52, 70, 40, 255))
    return img


def label(d: ImageDraw.ImageDraw, xy, text: str, size: int = 18, fill=(240, 230, 210, 255)):
    try:
        font = ImageFont.truetype(str(FONT), size)
    except OSError:
        font = ImageFont.load_default()
    d.text(xy, text, fill=fill, font=font, stroke_width=2, stroke_fill=BLACK)


def write_mockups() -> None:
    MOCKUPS.mkdir(parents=True, exist_ok=True)
    zoom = 5
    # 1. The compass prototype, magnified, beside the old and new strips.
    sheet = backdrop(1400, 760)
    d = ImageDraw.Draw(sheet)
    c = compass_render(2)
    sheet.alpha_composite(c.resize((c.width * zoom, c.height * zoom), Image.NEAREST), (40, 70))
    label(d, (40, 20), "A. Compass (built): gems carry the data, needle shows your facing  (x5)")
    plain = compass_render(2, gems=False)
    sheet.alpha_composite(plain.resize((plain.width * 3, plain.height * 3), Image.NEAREST), (560, 70))
    label(d, (560, 360), "the bezel without gems (x3)", 15)
    actual = backdrop(380, 140)
    actual.alpha_composite(c, ((380 - c.width) // 2, 6))
    sheet.alpha_composite(actual, (900, 70))
    label(d, (900, 220), "actual size at 1440p, top centre", 15)
    # Strip, magnified 3x: format 2 (calibrated) is 123 cells.
    s_lay = strip_layout(2)
    strip = Image.new("RGBA", (s_lay.width, s_lay.height))
    sd = ImageDraw.Draw(strip)
    for (x, y), rgb in zip(s_lay.cells, signal_colours(encode(SAMPLE), "strip")):
        sd.rectangle([x, y, x + 1, y + 1], fill=(*rgb, 255))
    sheet.alpha_composite(strip.resize((strip.width * 3, strip.height * 3), Image.NEAREST), (40, 560))
    label(d, (40, 520), "Strip fallback (/lore style strip): plaque, calibration greys, then data (x3)", 15)
    sheet.convert("RGB").save(MOCKUPS / "signal-compass.png")

    # 2. Other options, sketched.
    sheet = backdrop(1400, 520)
    d = ImageDraw.Draw(sheet)
    label(d, (40, 20), "B. Compass bar at top centre: a heading tape, data in the tick row", 18)
    bar = Image.new("RGBA", (900, 40), (13, 11, 9, 220))
    bd = ImageDraw.Draw(bar)
    bd.rectangle([0, 0, 899, 39], outline=BRONZE_LIGHT)
    for i, ch in enumerate("W  ·  ·  N  ·  ·  E"):
        if ch != " ":
            label(bd, (40 + i * 45, 6), ch, 18, GOLD if ch == "N" else (220, 200, 160, 255))
    colours = signal_colours(encode(SAMPLE), "strip")
    for i, rgb in enumerate(colours):
        bd.rectangle([20 + i * 7, 34, 20 + i * 7 + 4, 37], fill=(*rgb, 255))
    sheet.alpha_composite(bar, (250, 60))
    label(d, (40, 130), "Same capacity as the strip, read in one line. Heading needs GetPlayerFacing.", 14)
    label(d, (40, 200), "C. Hidden data: the compass shows only bronze gems and lights them for a second on", 18)
    label(d, (40, 228), "   a command or a new subzone. Cleaner, but a companion started late misses the first command.", 18)
    sheet.alpha_composite(plain, (60, 280))
    sheet.alpha_composite(c, (220, 280))
    label(d, (60, 380), "idle", 14)
    label(d, (220, 380), "for a moment after /lore loc", 14)
    sheet.convert("RGB").save(MOCKUPS / "signal-options.png")
    print(f"wrote {MOCKUPS.relative_to(ROOT)}/signal-compass.png, signal-options.png")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--mockups", action="store_true")
    args = ap.parse_args()
    write_art()
    if args.mockups:
        write_mockups()
