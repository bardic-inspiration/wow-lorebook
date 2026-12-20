"""Pixel bridge tests: Python encode/decode, and the Lua -> pixels -> Python round trip."""
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

from lorebook.capture import (corner_region, crop_around, decode_image, locate_strip, read_symbols, REGION_H,
                              REGION_W)
from lorebook.protocol import (FrameError, GameState, Mode, crc16, crc32, decode, encode, hover_hash)
from lorebook.signal import layout, signal_colours

REPO = Path(__file__).resolve().parents[2]


def draw(img: np.ndarray, colours, style: str, cell: int, x0: int, y0: int) -> np.ndarray:
    """Draw signal colours (plaque first) with the layout's positions, top-left at (x0, y0)."""
    lay = layout(style, cell)
    for (x, y), rgb in zip(lay.cells, colours):
        img[y0 + y:y0 + y + cell, x0 + x:x0 + x + cell] = rgb
    return img


def paint(frame: bytes, cell: int, corner: str = "topleft", w: int = 1920, h: int = 1080,
          noise: bool = True, seed: int = 0, style: str = "strip") -> np.ndarray:
    """Render a frame into a synthetic screenshot the way the addon draws it."""
    rng = np.random.default_rng(seed)
    img = rng.integers(0, 256, (h, w, 3), dtype=np.uint8) if noise else np.zeros((h, w, 3), np.uint8)
    lay = layout(style, cell)
    x0 = 0 if "left" in corner else w - lay.width
    y0 = 0 if corner.startswith("top") else h - lay.height
    return draw(img, signal_colours(frame, style), style, cell, x0, y0)


def region(img: np.ndarray, corner: str) -> np.ndarray:
    r = corner_region(corner, img.shape[1], img.shape[0])
    return img[r["top"]: r["top"] + r["height"], r["left"]: r["left"] + r["width"]]


SAMPLE = GameState(counter=7, mode=Mode.NPC, ui_map_id=1433, instance_id=0, player_x=0.3124,
                   player_y=0.6541, subzone_hash=crc32("Lakeshire"), npc_id=344, cursor_x=0.5,
                   cursor_y=0.25, quests=(20, 19, 97279, 16777215), hover_hash=hover_hash("Kingsblood"), flags=2)


def test_check_values():
    assert crc32("123456789") == 0xCBF43926
    assert crc16(b"123456789") == 0x29B1


def test_python_roundtrip():
    out = decode(encode(SAMPLE))
    assert out.quests == SAMPLE.quests
    assert out.npc_id == 344 and out.mode is Mode.NPC and out.counter == 7
    assert abs(out.player_x - SAMPLE.player_x) < 2e-5
    assert out.in_combat and not out.in_instance


def test_hover_hash_and_quest_slots():
    assert hover_hash("Kingsblood") == crc32("Kingsblood") & 0xFFFFFF and hover_hash("") == 0
    out = decode(encode(SAMPLE))
    assert out.hover_hash == hover_hash("Kingsblood") and out.version == 2
    many = decode(encode(GameState(quests=tuple(range(1, 25)))))
    assert many.quests == tuple(range(1, 20))  # 19 slots in v2


def test_version_1_frames_still_decode():
    # An addon not yet updated sends v1: 20 quest slots and no hover hash.
    body = bytearray(encode(GameState(quests=tuple(range(1, 20)), hover_hash=0)))
    body[81:84] = (20).to_bytes(3, "big")  # v1's 20th quest slot
    body[84] = (1 << 4) | (body[84] & 0x0F)
    body[85:87] = crc16(bytes(body[:85])).to_bytes(2, "big")
    out = decode(bytes(body))
    assert out.version == 1 and out.quests == tuple(range(1, 21)) and out.hover_hash == 0


def test_position_unavailable():
    out = decode(encode(GameState(ui_map_id=221, instance_id=48, flags=1)))
    assert out.player_x is None and out.in_instance


def test_corruption_rejected():
    data = bytearray(encode(SAMPLE))
    data[40] ^= 0x01  # one colour channel off by one, e.g. gamma drift
    with pytest.raises(FrameError):
        decode(bytes(data))
    with pytest.raises(FrameError):
        decode(b"\x00" * 87)


@pytest.mark.parametrize("cell", [1, 2, 3, 4])
@pytest.mark.parametrize("corner", ["topleft", "topright", "bottomleft", "bottomright"])
def test_pixel_roundtrip(cell, corner):
    img = paint(encode(SAMPLE), cell, corner, seed=cell)
    sub = region(img, corner)
    assert sub.shape[:2] == (REGION_H, REGION_W)
    loc = locate_strip(sub)
    assert loc is not None and loc.cell == cell
    assert decode_image(sub) == decode(encode(SAMPLE))


def test_primary_colours_inside_the_data():
    # Data cells can be pure red/green/blue too; the reader must still lock onto the plaque.
    state = GameState(instance_id=0xC030, player_x=0x0C00 / 65535, player_y=0.5)
    colours = signal_colours(encode(state))
    assert (255, 0, 0) in colours[7:] and (0, 255, 0) in colours[7:]
    out = decode_image(region(paint(encode(state), 2), "topleft"))
    assert out.instance_id == 0xC030


def test_missing_strip():
    with pytest.raises(FrameError):
        decode_image(np.zeros((REGION_H, REGION_W, 3), np.uint8))


def test_crop_clamps():
    img = np.zeros((1080, 1920, 3), np.uint8)
    assert crop_around(img, 0.0, 0.0, 320).shape == (320, 320, 3)
    assert crop_around(img, 1.0, 1.0, 5000).shape == (1080, 1080, 3)


@pytest.mark.skipif(shutil.which("lua5.1") is None and shutil.which("lua") is None, reason="no Lua interpreter")
def test_lua_frames_decode(tmp_path):
    """Run the addon's own encoder (mocked WoW API), paint its frames, decode them in Python."""
    lua = shutil.which("lua5.1") or shutil.which("lua")
    out = tmp_path / "frames.txt"
    res = subprocess.run([lua, "addon/tests/test_addon.lua", str(out)], cwd=REPO, capture_output=True, text=True)
    assert res.returncode == 0, res.stdout + res.stderr
    frames = dict(line.split(" ") for line in out.read_text().split("\n") if line)
    states = {}
    for name, hexdata in frames.items():
        style, cells = hexdata.split(":")
        rgb = [tuple(bytes.fromhex(cells[i:i + 6])) for i in range(0, len(cells), 6)]
        img = np.random.default_rng(len(name)).integers(0, 256, (1080, 1920, 3), dtype=np.uint8)
        draw(img, rgb, style, 3, 1500, 40)
        states[name] = decode_image(img)
    assert states["idle"].mode is Mode.IDLE and states["idle"].ui_map_id == 1433
    assert states["idle"].subzone_hash == crc32("Lakeshire")
    assert states["loc"].mode is Mode.LOCATION and states["loc"].quests == (20, 19, 97279)
    assert states["npc_secret"].npc_id == 0 and states["npc_secret"].target_hidden
    assert states["npc"].npc_id == 344 and states["npc"].counter == 3
    bfd = states["inspect_bfd"]
    assert bfd.mode is Mode.INSPECT and bfd.instance_id == 48 and bfd.player_x is None
    assert bfd.subzone_hash == crc32("Moonshrine Ruins")
    assert abs(bfd.cursor_x - 0.25) < 1e-4 and abs(bfd.cursor_y - 0.25) < 1e-4
    assert states["auto_loc"].subzone_hash == crc32("The Pool of Ask'ar")
    hov = states["inspect_hover"]
    assert hov.mode is Mode.INSPECT and hov.npc_id == 682 and hov.hover_hash == hover_hash("Stranglethorn Tiger")
    assert not states["auto_loc"].same_trigger(bfd)


# ---- signal format 2: video settings and the compass -----------------------------------------

def curve(img: np.ndarray, gamma: float = 1.0, brightness: float = 0.0, contrast: float = 1.0) -> np.ndarray:
    """A display transform like the game's Gamma / Brightness / Contrast sliders."""
    x = img.astype(np.float64) / 255
    x = x ** (1 / gamma)
    x = (x - 0.5) * contrast + 0.5 + brightness
    return np.clip(np.round(x * 255), 0, 255).astype(np.uint8)


@pytest.mark.parametrize("gamma,brightness,contrast", [
    (1.0, 0.0, 1.0), (1.4, 0.0, 1.0), (0.7, 0.0, 1.0), (1.0, 0.12, 1.0), (1.0, -0.1, 1.0),
    (1.0, 0.0, 1.3), (1.0, 0.0, 0.7), (1.3, 0.08, 0.85),
])
@pytest.mark.parametrize("style", ["strip", "compass"])
def test_survives_video_settings(gamma, brightness, contrast, style):
    img = curve(paint(encode(SAMPLE), 2, "topleft", style=style, seed=3), gamma, brightness, contrast)
    assert decode_image(img[:200, :400]) == decode(encode(SAMPLE))


def test_survives_the_readings_from_reifs_pc():
    """Tonight's readings: the header AA55FF came back as (186,110,253), 0 as 6, 255 as 253. Map
    each level the way that screen did, plus a cross-channel shift of up to 12, and still decode."""
    lut = {0: 6, 85: 110, 170: 186, 255: 253}
    rng = np.random.default_rng(7)
    img = paint(encode(SAMPLE), 2, style="compass", noise=False)
    out = img.copy()
    for v, to in lut.items():
        out[img == v] = to
    out = np.clip(out.astype(int) + rng.integers(-12, 13, out.shape), 0, 255).astype(np.uint8)
    loc = locate_strip(out[:200, :200])
    frame, info = read_symbols(out[:200, :200], loc)
    assert decode(frame) == decode(encode(SAMPLE))
    assert 0.3 < info.margin < 1.0


@pytest.mark.parametrize("cell", [2, 3, 4])
def test_compass_roundtrip_anywhere(cell):
    img = np.random.default_rng(cell).integers(0, 256, (1440, 2560, 3), dtype=np.uint8)
    draw(img, signal_colours(encode(SAMPLE), "compass"), "compass", cell, 1237, 9)
    loc = locate_strip(img)
    assert loc is not None and (loc.layout, loc.cell) == ("compass", cell)
    assert decode_image(img) == decode(encode(SAMPLE))


def test_flattened_colours_are_refused():
    img = paint(encode(SAMPLE), 2, noise=False)
    flat = (img.astype(int) // 12 + 100).astype(np.uint8)  # greys squeezed under the minimum gap
    with pytest.raises(FrameError):
        decode_image(flat[:20, :400])


def test_layout_lua_matches_python():
    """addon/WoWLorebook/Layout.lua is generated from signal.py; regenerate with
    `python scripts/gen_layout.py` after changing the compass."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("gen_layout", REPO / "scripts" / "gen_layout.py")
    gen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen)
    assert (REPO / "addon" / "WoWLorebook" / "Layout.lua").read_text() == gen.render()


class FakeShot:
    def __init__(self, screen: np.ndarray):
        self.screen = screen  # RGB, whole virtual screen
        self.monitors = [None, {"left": 0, "top": 0, "width": screen.shape[1], "height": screen.shape[0]}]
        self.grabs: list[dict] = []

    def grab(self, box):
        self.grabs.append(box)
        part = self.screen[box["top"]:box["top"] + box["height"], box["left"]:box["left"] + box["width"]]
        bgra = np.zeros(part.shape[:2] + (4,), np.uint8)
        bgra[..., :3] = part[..., ::-1]
        return bgra


def test_screen_reader_finds_and_follows_the_compass(monkeypatch):
    import sys
    import types

    from lorebook import capture

    screen = np.full((1440, 2560, 3), 40, np.uint8)
    draw(screen, signal_colours(encode(SAMPLE), "compass"), "compass", 2, 1238, 4)
    fake = FakeShot(screen)
    monkeypatch.setitem(sys.modules, "mss", types.SimpleNamespace(mss=lambda: fake))
    reader = capture.ScreenReader("topleft")
    assert reader.read() == decode(encode(SAMPLE))
    assert reader.info.layout == "compass" and (reader.info.x, reader.info.y) == (1238 + 35, 4 + 1)
    assert fake.grabs[-1]["width"] < 120  # reads a small box once found
    # Dragged elsewhere: a few misses, then a monitor-wide search finds it again.
    screen[:] = 40
    draw(screen, signal_colours(encode(SAMPLE), "compass"), "compass", 2, 300, 700)
    monkeypatch.setattr(capture.ScreenReader, "SEARCH_EVERY", 0.0)
    results = [reader.read() for _ in range(capture.ScreenReader.SEARCH_AFTER + 1)]
    assert results[-1] == decode(encode(SAMPLE)) and reader.info.y == 701
