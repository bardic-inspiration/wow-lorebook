# UI design

A proposal for making the overlay look and behave like part of the game rather than a window on
top of it. Nothing here is built yet; the choices waiting on the developer are under
[Open questions](#open-questions). Mockups: the "Lorebook overlay UI mockups" canvas
(<https://claude.ai/artifact/CKybGYvkoNMgwihZmLXGov>, private to the owner).

## Where the UI can live

Data flows one way: the addon draws the strip, the companion reads it (D-2). An addon can't read
files or sockets while the game runs, and the companion never sends input (INV-1), so **text the
model writes can't reach a native WoW frame**. That settles the main question:

| Option | What it shows | Native feel | Cost |
|---|---|---|---|
| **External overlay, styled to match** (today, restyled) | Everything, including streamed narration | Good if the art, type, placement and behaviour match the game | Qt only; no protocol change |
| **Overlay placed and steered by the addon** | Same | Better: moved with an in-game control, scaled with the UI, hides with the UI | Protocol v2: about 10 more bytes on the strip |
| **Native frames in the addon** | Only what is baked into the addon before the game starts (tidbits, fact cards), never live narration | Fully native: real tooltips and frames | A build step that writes a Lua data file; a `/reload` to pick up a new one |

The recommendation is the first two together, with the third as an optional extra
([Recommendation](#recommendation)).

## What makes UI feel native in WoW

Patterns from the game's own frames:

- **Two surfaces.** Things that pop up over the world are **dark and see-through** with a thin
  edge: tooltips, the retail talking head, raid warnings. Things you sit and read are
  **parchment**: the quest log, quest dialogue, mail, books and letters.
- **Textured frames, not vector shapes.** Borders are 9-slice textures with square or barely
  rounded corners, an inner bevel and corner pieces. A smooth rounded rectangle with a gradient
  reads as a web card.
- **Type.** Friz Quadrata for most text, Morpheus (carved capitals) for quest titles, mail and
  book text, Arial Narrow for chat
  ([Wowhead's font guide](https://www.wowhead.com/classic/cn/guide/changing-wow-text-font)).
- **Colour order.** Gold titles (the game's `NORMAL_FONT_COLOR`, `#FFD100`), white or cream body,
  grey for secondary lines, green for friendly names. Text has a 1 px dark shadow over the world.
- **Placement.** Default UI fills the corners and edges: unit frames top left, minimap and quest
  tracker top right and right, chat bottom left, action bars bottom centre, bags and menu bottom
  right. Transient story text goes **bottom centre above the action bars** (retail's talking head)
  or **top centre** (zone text). Classic has no talking head frame, so the bottom-centre slot is
  free.
- **Motion.** Short fades (zone text fades in and out; tooltips appear at once). Nothing loops.
- **Manners.** Game UI moves out of the way: it hides with Alt+Z, closes under the world map, and
  waits during combat.

Patterns from popular addons that present story text:

- **Immersion** (MunkDev, about 8.4M downloads, has a Forever and Classic build) replaces quest
  and gossip frames with a talking-head style panel, keyboard driven: one key skips, accepts and
  advances; number keys pick options; the UI can hide while you read
  ([CurseForge](https://www.curseforge.com/wow/addons/immersion)).
- **DialogueUI** (Peterodox, about 9.5M downloads, Forever and Classic builds) offers light and
  dark quest themes, and parchment or metal book themes for item text; adjustable font size;
  keyboard and gamepad control ([CurseForge](https://www.curseforge.com/wow/addons/dialogueui)).
- **LoreTeller Vanilla** (Classic Era) narrates quest story with a small talking-head portrait or
  icon that can be shrunk or turned off, and a manual mode that queues lines for a keybind
  ([CurseForge](https://www.curseforge.com/wow/addons/loreteller-vanilla)).
- **Questie** adds lines to the game's own NPC tooltips rather than opening windows: the cheapest
  way to add information that looks native.

Takeaways: a dark panel for what pops up and parchment for what you read; an icon slot where a
talking head has a face; keyboard first; size and visuals adjustable down to "almost nothing"; add
to the game's own tooltip where you can.

## What looks foreign today

`companion/lorebook/ui/widgets.py` and `theme.py`:

- A 10 px rounded rectangle with a smooth parchment gradient and a 2 px brown line: a web card.
- Georgia for title and body.
- Default spot bottom right, 560 px wide: over the bags and the lower quest tracker.
- The credit line spells out page names in a long sentence.
- The quest log overlay duplicates the game's quest log in a second style.
- The NPC prompt and bio editor are plain desktop dialogs.
- It ignores the game's UI scale and stays up when the UI is hidden or the map is open.

## Proposal

### Narration panel

- **Dark panel by default**, parchment as a setting. Near-black at about 86% opacity, 1 px black
  outer line, thin bronze inner line, 3 px corners; drawn from a 9-slice texture we make ourselves
  (no Blizzard art).
- **Layout:** a round icon slot on the left (compass for Location, speech for NPC chat, eye for
  Inspect); title in gold display capitals, subzone or zone beside it in grey; 2 or 3 sentences of
  cream body text with a 1 px shadow; one grey line at the bottom: `warcraft.wiki.gg · CC BY-SA`
  and the recall key. Page names move to the journal.
- **Size:** about 520 px wide at 1080p, scaled by the game's UI scale (needs protocol v2; until
  then, by `font_size`).
- **Placement:** bottom centre above the action bars by default; any anchor still allowed.
- **Motion:** fade and rise 6 px over 200 ms in, fade 400 ms out; text streams as now. No other
  animation.

### Journal (recall)

The recall key opens a parchment book: a list of the last `history_size` narrations on the left
(place or NPC, mode, how long ago), the chosen one on the right with the fact cards it drew from
and links to its wiki pages, and Older / Newer buttons. It's clickable while open and closes with
Esc or the recall key. This replaces stepping through old narrations over the world, and is
where the sources live.

### Other windows

- **Quest log overlay:** fold it into the journal as a "Nearby" page, or drop it; the game has a
  quest log (open question).
- **NPC prompt:** a dark one-line box styled like the chat edit box, bottom centre where the
  narration will appear.
- **Bio editor:** parchment, same frame as the journal.

### Type

The game's fonts are Blizzard's and can't ship in the repo. Bundle open stand-ins under the SIL
Open Font License: **Cinzel** for titles (carved capitals, close to Morpheus) and **Alegreya** for
body (a flared serif with the warmth of Friz Quadrata). Config keys `font_title` and `font_body`
take a font file path, so a player can point at fonts they own.

### Addon-side changes (protocol v2)

- **`/lore move`** shows a frame the player drags and sizes in game, like other addons' movers.
  Its rectangle and `UIParent:GetEffectiveScale()` go on the strip, so the overlay lands exactly
  there, at the UI's scale. Saved in the addon's SavedVariables.
- **Step-aside flags:** UI hidden (`UIParent:IsShown()`), world map or a large panel open,
  loading or cinematic. The companion fades the panel and holds new narration until they clear.
  **In combat** is already on the strip (flag value 2): holding narration during combat needs no
  protocol change.
- Size: rectangle as four uint16 (8 bytes), scale and the new flags in 2 bytes; the frame grows
  from 87 to 99 bytes (33 cells) under version 2.

### Native extras (optional)

A local or public build can also write `LorebookData.lua` into the addon: one short tidbit per
NPC and subzone. The addon then adds a "Lore:" line to the game's own NPC tooltip, Questie-style,
with no model and no overlay. Public addon builds carry only public tidbits (D-29). New data needs
a `/reload`.

### Performance

- Paint the 9-slice from cached pixmaps; no blur, no shadow effects computed per frame.
- Batch streamed tokens to about 20 repaints a second instead of one per token; a translucent
  window repaints whole.
- Only fades animate, and only on show and hide.

## Recommendation

1. Restyle the overlay: dark narration panel, bottom centre, open stand-in fonts, parchment
   journal for recall and sources. Hold narration during combat with the existing flag.
2. Then protocol v2: `/lore move`, UI scale, and the step-aside flags. This is what makes it
   behave like a game frame.
3. Tooltip lore lines from baked data later, if wanted.

## Open questions

- Dark panel by default with parchment as a setting, or parchment by default?
- Bottom centre as the default spot?
- Go ahead with protocol v2 (`/lore move`, UI scale, step-aside flags)?
- Keep the quest log overlay, fold it into the journal, or drop it?
- Add the native tooltip lore line from baked tidbits?
- Bundle the open stand-in fonts, or default to the system serif and let players add fonts?
