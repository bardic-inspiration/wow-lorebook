"""Pixel bridge tests: Python encode/decode, and the Lua -> pixels -> Python round trip."""
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

from lorebook.capture import corner_region, crop_around, decode_image, locate_strip, REGION_H, REGION_W
from lorebook.protocol import (CELL_COUNT, FrameError, GameState, Mode, crc16, crc32, decode, encode)

REPO = Path(__file__).resolve().parents[2]


def paint(frame: bytes, cell: int, corner: str = "topleft", w: int = 1920, h: int = 1080,
          noise: bool = True, seed: int = 0) -> np.ndarray:
    """Render a frame into a synthetic screenshot the way the addon draws it."""
    rng = np.random.default_rng(seed)
    img = rng.integers(0, 256, (h, w, 3), dtype=np.uint8) if noise else np.zeros((h, w, 3), np.uint8)
    strip_w = cell * CELL_COUNT
    x0 = 0 if "left" in corner else w - strip_w
    y0 = 0 if corner.startswith("top") else h - cell
    for i in range(CELL_COUNT):
        img[y0:y0 + cell, x0 + i * cell: x0 + (i + 1) * cell] = list(frame[i * 3: i * 3 + 3])
    return img


def region(img: np.ndarray, corner: str) -> np.ndarray:
    r = corner_region(corner, img.shape[1], img.shape[0])
    return img[r["top"]: r["top"] + r["height"], r["left"]: r["left"] + r["width"]]


SAMPLE = GameState(counter=7, mode=Mode.NPC, ui_map_id=1433, instance_id=0, player_x=0.3124,
                   player_y=0.6541, subzone_hash=crc32("Lakeshire"), npc_id=344, cursor_x=0.5,
                   cursor_y=0.25, quests=(20, 19, 97279, 16777215), flags=2)


def test_check_values():
    assert crc32("123456789") == 0xCBF43926
    assert crc16(b"123456789") == 0x29B1


def test_python_roundtrip():
    out = decode(encode(SAMPLE))
    assert out.quests == SAMPLE.quests
    assert out.npc_id == 344 and out.mode is Mode.NPC and out.counter == 7
    assert abs(out.player_x - SAMPLE.player_x) < 2e-5
    assert out.in_combat and not out.in_instance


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


def test_header_colour_repeated_later_in_strip():
    # Cell 3 (instance id + player X high byte) can equal the header colour; the reader must
    # still lock onto the first cell. (Cell 2 cannot: action byte 0xAA would be mode 10.)
    state = GameState(instance_id=0xAA55, player_x=0xFF00 / 65535, player_y=0.5)
    frame = encode(state)
    assert frame[6:9] == b"\xAA\x55\xFF"
    out = decode_image(region(paint(frame, 2), "topleft"))
    assert out.instance_id == 0xAA55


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
        img = paint(bytes.fromhex(hexdata), 3, "topright", seed=len(name))
        states[name] = decode_image(region(img, "topright"))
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
    assert not states["auto_loc"].same_trigger(bfd)
