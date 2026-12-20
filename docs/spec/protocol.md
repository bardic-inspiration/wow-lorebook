# Signal protocol

The frame the addon draws and the companion reads: layout, how it's drawn as a compass or a strip,
updates, triggers and hashes.
Part of [`SPEC.md`](../../SPEC.md).

## Frame layout (version 2)

Big-endian, 87 bytes. Version 2 gives the last 3 quest bytes to what the cursor is on (see D-41);
the companion still reads version 1 frames (20 quests, no hover) from an addon not yet updated.

| Offset | Bytes | Field |
|---|---|---|
| 0 | 3 | Sync header `AA 55 FF` |
| 3 | 1 | Action: high nibble trigger counter 0-15, low nibble mode (0 idle, 1 inspect, 2 location, 3 npc) |
| 4 | 2 | uiMapID (`C_Map.GetBestMapForUnit`) |
| 6 | 2 | Instance map ID (`GetInstanceInfo`, 0 outside instances) |
| 8 | 2 | Player X, uint16 = x * 65535 (0 when unavailable) |
| 10 | 2 | Player Y |
| 12 | 4 | CRC32 of `GetSubZoneText()` (0 if empty) |
| 16 | 4 | Target NPC ID from `UnitGUID("target")` (0 if none, not a creature, or secret). In Inspect, the NPC ID of the creature under the cursor when there is one |
| 20 | 2 | Cursor X normalized, uint16 |
| 22 | 2 | Cursor Y normalized from top, uint16 |
| 24 | 57 | 19 active quest IDs, uint24 each, 0-padded |
| 81 | 3 | Hovered name: low 24 bits of the CRC-32 of what the cursor is on, read at an Inspect trigger (0 otherwise) |
| 84 | 1 | High nibble protocol version (2); low nibble flags: 1 in instance, 2 in combat, 4 target hidden, 8 position unavailable |
| 85 | 2 | CRC-16/CCITT-FALSE over bytes 0-84 |

Quest IDs take 3 bytes because Forever quest IDs exceed 65,535 (see D-3).

## Drawing the frame (signal format 2)

The frame is drawn as 123 solid square cells, each `cell` x `cell` physical pixels. Every channel
of a cell carries one 2-bit symbol as one of four levels, 0, 85, 170 or 255 (see D-38):

- **Plaque**, 7 cells: three primaries that mark the layout (strip: red, green, blue; compass: red,
  blue, green), then four calibration greys at the four levels, darkest first.
- **Data**, 116 cells: the 87 bytes as 348 symbols, each byte's 4 symbols most significant first,
  filling R, G, B of each cell in turn (the last cell is padded with zeros).

The reader finds the plaque by its primaries, reads the four greys as drawn on screen, and decodes
each channel with thresholds halfway between neighbouring greys. So in-game Gamma, Brightness and
Contrast, and any other curve that keeps the four levels in order and apart (at least 16 per
channel), leave the frame readable with no setting to change. Colours squashed until neighbouring
greys run together are refused as "levels too close", and anything that changes pixels unevenly
fails the CRC; neither ever returns wrong data.

Two layouts, chosen with `/lore style`:

| Layout | Where | Cell size | Size at cell 2 |
|---|---|---|---|
| `compass` (default) | Top centre, movable (`/lore move`) | 2-4 (default 2) | 84 x 90 px |
| `strip` | One row in a screen corner (`/lore corner`) | 1-4 | 246 x 2 px |

- **Compass:** the plaque sits along the top of a round bezel; the data cells are two rings of gems
  (62 outer, 54 inner) set in it, with our own face and a needle that turns with the player's
  facing. Cell positions are integer pixels generated in Python and written to
  `addon/WoWLorebook/Layout.lua` (`scripts/gen_layout.py`), so both sides agree exactly; the art
  is our own, drawn by `scripts/make_compass_art.py` (no Blizzard art). Mockups:
  [`docs/mockups/signal-compass.png`](../mockups/signal-compass.png).
- **Strip:** the 123 cells in a row, left to right, plaque first.

Both frames have no parent, so they ignore UI scale and stay visible with the UI hidden (Alt+Z).
Colours are `SetColorTexture(level/255, ...)`.

The reader looks first in the configured corner, then searches the whole monitor, and from then on
grabs only a small box around the signal; after 5 failed reads it searches again (at most every
2 seconds), so moving the compass or switching style needs no restart.

## Updates

The signal is redrawn on events, not continuously: on a trigger, a subzone change, entering the
world, a display or UI-scale change, slash commands, and a heartbeat every 30 seconds
(`heartbeat` in the addon's saved settings). Between redraws the gems stay still, so the compass
doesn't flicker. `/lore live` switches back to redrawing twice a second. The cursor and position
are read at trigger time, so Inspect, Location, automatic Location and pre-warm work the same in
either mode; only the nearby-quest labels the companion shows between triggers can be up to one
heartbeat old (see D-39).

## Triggers
The trigger counter increments on every `/lore inspect|loc|npc`, the buttons under the compass,
the key bindings, and auto-Location (subzone change). The companion fires when (counter, mode) differs from the last frame it saw, ignoring
the first frame after it starts. Mode stays set until the next trigger.

## Secret values (Forever)
`UnitGUID` can be secret when unit identity is restricted. The addon checks `issecretvalue` /
`canaccessvalue` before reading any value and sends 0 plus the `target hidden` flag instead.

## What the cursor is on
At an Inspect trigger the addon reads, once:

- a creature under the cursor (`UnitExists("mouseover")`, players skipped): its NPC ID goes in the
  NPC field and its name's hash in the hover field;
- otherwise a world object's tooltip: `GameTooltip` shown and owned by `UIParent` (a button's
  tooltip is owned by the button), whose first line (`GameTooltipTextLeft1`) is the object's name,
  such as a herb, a chest or a sign. Its hash goes in the hover field and the NPC field keeps the
  target.

Both stay as read until the next trigger; other triggers send 0. Secret values are skipped as
everywhere else. The Inspect button can't read the world under the cursor while the cursor is on
the button, so it arms Inspect instead: the next creature or object tooltip the cursor meets within
8 seconds fires it, or, with no tooltip, the cursor resting on the world for a second. A right-click
or a second click cancels.

## Hashes
- Hover hash: CRC-32/IEEE of the UTF-8 name, low 24 bits (`P.hoverHash`, `protocol.hover_hash`).
  The database hashes the same English names, so it has the same locale limits as the subzone hash.
- Subzone hash: CRC-32/IEEE of the UTF-8 `GetSubZoneText()` (client locale). The database stores
  CRC-32 of English subzone names, so non-English clients need localized names, which v1 doesn't have (see D-4).
- Checksum: CRC-16/CCITT-FALSE (poly 0x1021, init 0xFFFF) over bytes 0-84.
- The sync header `AA 55 FF` is checked after decoding; it no longer marks the strip on screen
  (the plaque does).
