"""Signal protocol v2 (v1 still decodes): byte layout, checksums, encode/decode.

Mirrors addon/WoWLorebook/Protocol.lua. See docs/spec/protocol.md for the table.
"""
from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass, field
from enum import IntEnum

HEADER = b"\xAA\x55\xFF"
HEADER_RGB = (0xAA, 0x55, 0xFF)
VERSION = 2
FRAME_BYTES = 87
MAX_QUESTS = 19  # v2; v1 frames carry 20
HOVER_OFFSET = 81  # v2: 3 bytes, the low 24 bits of the CRC-32 of the hovered name


class Mode(IntEnum):
    IDLE = 0
    INSPECT = 1
    LOCATION = 2
    NPC = 3


class Flag(IntEnum):
    IN_INSTANCE = 1
    IN_COMBAT = 2
    TARGET_HIDDEN = 4
    POSITION_UNAVAILABLE = 8


class FrameError(ValueError):
    """Raised when bytes do not form a valid frame."""


def crc32(text: str | bytes) -> int:
    """CRC-32/IEEE, matching Protocol.lua's subzone hash (UTF-8 bytes)."""
    if isinstance(text, str):
        text = text.encode("utf-8")
    return zlib.crc32(text) & 0xFFFFFFFF


def hover_hash(name: str) -> int:
    """The hovered-name hash a v2 frame carries: the low 24 bits of the name's CRC-32 (0 for none)."""
    return crc32(name) & 0xFFFFFF if name else 0


def crc16(data: bytes) -> int:
    """CRC-16/CCITT-FALSE."""
    crc = 0xFFFF
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
    return crc


@dataclass(frozen=True)
class GameState:
    counter: int = 0
    mode: Mode = Mode.IDLE
    ui_map_id: int = 0
    instance_id: int = 0
    player_x: float | None = None  # 0..1, None when unavailable
    player_y: float | None = None
    subzone_hash: int = 0
    npc_id: int = 0
    cursor_x: float = 0.0  # 0..1 from left
    cursor_y: float = 0.0  # 0..1 from top
    quests: tuple[int, ...] = field(default_factory=tuple)
    hover_hash: int = 0  # v2: what the cursor is on (tooltip name), see docs/spec/protocol.md
    flags: int = 0
    version: int = VERSION

    @property
    def in_instance(self) -> bool:
        return bool(self.flags & Flag.IN_INSTANCE)

    @property
    def in_combat(self) -> bool:
        return bool(self.flags & Flag.IN_COMBAT)

    @property
    def target_hidden(self) -> bool:
        return bool(self.flags & Flag.TARGET_HIDDEN)

    def same_trigger(self, other: "GameState | None") -> bool:
        return other is not None and other.counter == self.counter and other.mode == self.mode


def _u16(f: float | None) -> int:
    if f is None or f != f:
        return 0
    return int(round(min(max(f, 0.0), 1.0) * 65535))


def encode(state: GameState) -> bytes:
    """Encode a state exactly as the addon does (used by tests and the simulator)."""
    flags = state.flags
    if state.player_x is None or state.player_y is None:
        flags |= Flag.POSITION_UNAVAILABLE
    body = bytearray(HEADER)
    body.append(((state.counter % 16) << 4) | (int(state.mode) & 0x0F))
    body += struct.pack(">HHHHIIHH", state.ui_map_id, state.instance_id, _u16(state.player_x),
                        _u16(state.player_y), state.subzone_hash, state.npc_id,
                        _u16(state.cursor_x), _u16(state.cursor_y))
    quests = list(state.quests[:MAX_QUESTS]) + [0] * (MAX_QUESTS - len(state.quests[:MAX_QUESTS]))
    for q in quests:
        body += q.to_bytes(3, "big")
    body += (state.hover_hash & 0xFFFFFF).to_bytes(3, "big")
    body.append((VERSION << 4) | (flags & 0x0F))
    body += crc16(bytes(body)).to_bytes(2, "big")
    assert len(body) == FRAME_BYTES
    return bytes(body)


def decode(data: bytes) -> GameState:
    if len(data) != FRAME_BYTES:
        raise FrameError(f"expected {FRAME_BYTES} bytes, got {len(data)}")
    if data[:3] != HEADER:
        raise FrameError("bad sync header")
    if crc16(data[:85]) != int.from_bytes(data[85:87], "big"):
        raise FrameError("checksum mismatch")
    version = data[84] >> 4
    if version not in (1, 2):
        raise FrameError(f"unsupported protocol version {version} (update the addon and the companion together)")
    flags = data[84] & 0x0F
    action = data[3]
    try:
        mode = Mode(action & 0x0F)
    except ValueError as exc:
        raise FrameError(f"unknown mode {action & 0x0F}") from exc
    map_id, inst, px, py, sub, npc, cx, cy = struct.unpack(">HHHHIIHH", data[4:24])
    quests = []
    for i in range(MAX_QUESTS if version == 2 else 20):
        q = int.from_bytes(data[24 + i * 3: 27 + i * 3], "big")
        if q:
            quests.append(q)
    hover = int.from_bytes(data[HOVER_OFFSET:HOVER_OFFSET + 3], "big") if version == 2 else 0
    pos_missing = bool(flags & Flag.POSITION_UNAVAILABLE)
    return GameState(
        counter=action >> 4, mode=mode, ui_map_id=map_id, instance_id=inst,
        player_x=None if pos_missing else px / 65535, player_y=None if pos_missing else py / 65535,
        subzone_hash=sub, npc_id=npc, cursor_x=cx / 65535, cursor_y=cy / 65535,
        quests=tuple(quests), hover_hash=hover, flags=flags, version=version,
    )
