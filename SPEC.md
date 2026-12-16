# WoW Lorebook Overlay — Specification

`status: current`

The design document: **what to build**, in the present tense. Why things are
the way they are lives in [`DECISIONS.md`](DECISIONS.md); how the spec got
here lives in git (`git log -- SPEC.md`). How to install and use it is in
[`README.md`](README.md).

## Purpose & non-goals

A lore narrator for **World of Warcraft: Forever**, for one player on their
own PC. A small addon broadcasts the player's game state as a strip of
coloured pixels in a screen corner. A Python companion reads the strip, looks
up lore, quests and NPCs in a local SQLite database, asks a local llama.cpp
model, and streams the answer into a parchment overlay drawn over the game.
Everything runs locally; nothing goes to an online model.

**Non-goals:**

- Sending input to the game, automating play, or reading game memory. The
  addon only reads state through the addon API and draws pixels.
- Training or fine-tuning a model on wiki text. Lore is looked up at play
  time only.
- Non-English clients in v1 (see D-4).
- Lore from expansions after the Classic era.
- Shipping or hosting a model. The player runs `llama-server` themselves.

## Concepts

| Term | Meaning |
|---|---|
| Strip | The row of 29 solid colour cells the addon draws in a screen corner. Carries one frame. |
| Frame | 87 bytes of game state plus a checksum. Layout in [`docs/spec/protocol.md`](docs/spec/protocol.md). |
| Mode | What the player asked for: Location, NPC chat or Inspect. |
| Trigger | A change in the frame's (counter, mode) pair. One trigger, one narration. |
| Lore entry | A row in the database's lore table: title, summary, full text and source URL, tied to a zone, subzone or NPC. |
| Seed lore | Short hand-written summaries in `data/seed/`, used where no wiki page was scraped. |
| Bio | The player's own character notes (`~/.wow-lorebook/bio.md`), added to every prompt. |
| Text model, vision model | The two `llama-server` endpoints. One VLM can serve both. |

## Design

```
WoW Forever client                       Player's PC
┌──────────────────────┐   screen    ┌──────────────────────────────────────┐
│ addon/WoWLorebook     │  pixels    │ companion/lorebook                    │
│  Core.lua  events,    │ ─────────▶ │  capture.py  read + decode the strip  │
│            slash cmds │            │  app.py      trigger → mode → worker  │
│  Protocol.lua encoder │            │  context.py  lore + quests + NPCs →   │
└──────────────────────┘            │              prompt                    │
                                     │  llm.py      llama-server (streaming) │
data/lorebook.sqlite  ◀── db.py ──── │  ui/         overlays, quest log, bio │
  built by scripts/build_db.py       └──────────────────────────────────────┘
```

### Addon

- Loads on Forever (interface 16001) and Classic Era (11508), feature-detecting
  each API (see D-1).
- Redraws the strip on state changes: map, position, subzone, target, quest
  log, cursor at trigger time. The strip frame has no parent, so it ignores UI
  scale and stays visible with the UI hidden.
- Slash commands: `/lore inspect | loc | npc` trigger a mode; `/lore show |
  hide | corner <c> | cell 1-4 | auto | status` manage the strip.
- Entering a new subzone fires Location on its own, at most once every 90
  seconds; asking again in the same subzone always fires (see D-8).
- A unit whose identity is a secret value sends NPC ID 0 and the
  `target hidden` flag (see D-9).

### Protocol

87 bytes, sync header, version nibble and CRC-16. A frame that fails the
checksum is rejected, never half-read. Full layout:
[`docs/spec/protocol.md`](docs/spec/protocol.md).

### Companion

- **Reader** polls the configured corner (default 10 Hz) with `mss`, detects
  the cell size from the sync header, and decodes frames.
- **Trigger detector** fires when (counter, mode) changes, ignoring the first
  frame after start.
- **Context builder** resolves the place (uiMapID, instance, subzone hash,
  position) and assembles a prompt per mode:
  - *Location:* zone and subzone lore, plus a hint when a quest objective,
    giver or turn-in is within `location_radius` of the player.
  - *NPC chat:* the target's lore and quest roles; keeps the last few lines of
    conversation per NPC.
  - *Inspect:* a screenshot crop around the cursor, sent to the vision model
    with the zone's lore.
- **LLM client** talks to `llama-server`'s OpenAI-compatible API, streaming
  tokens (see D-7). Defaults: text on port 8080, vision on 8081.
- **Overlays** (PyQt6): the narration panel fades in, streams, and fades out
  25 seconds after it finishes; clicks pass through unless locked. Also a quest
  log, a bio editor and an NPC prompt box. Optional system-wide hotkeys via
  `pynput`.
- Settings live in `~/.wow-lorebook/config.toml` (`--write-config` creates it).

### Data

- **Quests, NPCs, items, objects, zones** come from QuestieDB's own Forever
  export, at pinned revisions (see D-5). `scripts/fetch_sources.sh` fetches
  and exports them to `data/build/*.jsonl`.
- **Lore** comes from warcraft.wiki.gg article pages, scraped politely and
  cached (see D-6), with seed lore as the fallback. Sections about later
  expansions are dropped. Every lore row keeps its source URL, and the overlay
  credits the pages it used.
- Dungeon rooms Questie lacks are added as synthetic subzones so the strip's
  subzone hash still resolves (see D-10).
- `scripts/build_db.py` rebuilds `data/lorebook.sqlite` from scratch; FTS5
  indexes the lore text. The database records its sources in a `meta` table.
- Generated data stays out of git; the built database is published as a
  release asset (see D-11).

## Invariants

- **INV-1** — The addon never sends input to the game or reads anything but
  the addon API; the companion never sends input to the game.
- **INV-2** — A frame is used only if its sync header, version and CRC-16
  check out.
- **INV-3** — The scraper obeys warcraft.wiki.gg's robots.txt, waits between
  requests, and stores the source URL of every entry.
- **INV-4** — A secret value is never read; it is replaced by 0 and a flag.

## Open questions

- Has the strip been read correctly on a real Windows display (scaling, HDR
  off, Windowed Fullscreen)? Not yet checked in game.
- How do real llama.cpp models respond to the prompts? Only tested against
  the stand-in server (`lorebook.mockllm`); prompts may need tuning.
- Do the Qt overlays stay on top and click-through over the game on Windows,
  and do the `pynput` hotkeys work while the game has focus?
- Which zones get wiki lore next? Today: Redridge Mountains and Blackfathom
  Deeps.
