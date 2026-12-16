# Pixel-strip protocol

The frame the addon draws and the companion reads: layout, rendering, triggers and hashes.
Part of [`SPEC.md`](../../SPEC.md).

## Frame layout (version 1)

Big-endian, 87 bytes, drawn as 29 RGB cells (3 bytes per cell).

| Offset | Bytes | Field |
|---|---|---|
| 0 | 3 | Sync header `AA 55 FF` |
| 3 | 1 | Action: high nibble trigger counter 0-15, low nibble mode (0 idle, 1 inspect, 2 location, 3 npc) |
| 4 | 2 | uiMapID (`C_Map.GetBestMapForUnit`) |
| 6 | 2 | Instance map ID (`GetInstanceInfo`, 0 outside instances) |
| 8 | 2 | Player X, uint16 = x * 65535 (0 when unavailable) |
| 10 | 2 | Player Y |
| 12 | 4 | CRC32 of `GetSubZoneText()` (0 if empty) |
| 16 | 4 | Target NPC ID from `UnitGUID("target")` (0 if none, not a creature, or secret) |
| 20 | 2 | Cursor X normalized, uint16 |
| 22 | 2 | Cursor Y normalized from top, uint16 |
| 24 | 60 | 20 active quest IDs, uint24 each, 0-padded |
| 84 | 1 | High nibble protocol version (1); low nibble flags: 1 in instance, 2 in combat, 4 target hidden, 8 position unavailable |
| 85 | 2 | CRC-16/CCITT-FALSE over bytes 0-84 |

Quest IDs take 3 bytes because Forever quest IDs exceed 65,535 (see D-3). Each cell is N x N physical pixels (default 2, configurable 1-4); the reader detects N from the header.

## Rendering
- 29 solid cells, left to right, in the configured corner (`/lore corner`), each `cell` x `cell`
  physical pixels (`/lore cell 1-4`, default 2). The frame has no parent, so it ignores UI scale
  and stays visible when the UI is hidden (Alt+Z).
- Colours are `SetColorTexture(byte/255, ...)`. Anything that alters colours (HDR, colour filters,
  Windows Night Light, NVIDIA/AMD filters, ReShade) breaks the checksum; the reader then reports
  "checksum mismatch" instead of returning wrong data.

## Triggers
The trigger counter increments on every `/lore inspect|loc|npc` and on auto-Location (subzone
change). The companion fires when (counter, mode) differs from the last frame it saw, ignoring
the first frame after it starts. Mode stays set until the next trigger.

## Secret values (Forever)
`UnitGUID` can be secret when unit identity is restricted. The addon checks `issecretvalue` /
`canaccessvalue` before reading any value and sends 0 plus the `target hidden` flag instead.

## Hashes
- Subzone hash: CRC-32/IEEE of the UTF-8 `GetSubZoneText()` (client locale). The database stores
  CRC-32 of English subzone names, so non-English clients need localized names, which v1 doesn't have (see D-4).
- Checksum: CRC-16/CCITT-FALSE (poly 0x1021, init 0xFFFF) over bytes 0-84.
