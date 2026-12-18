# WoW Lorebook Overlay — Specification

`status: current`

The design document: **what to build**, in the present tense. Why things are
the way they are lives in [`DECISIONS.md`](DECISIONS.md); how the spec got
here lives in git (`git log -- SPEC.md`). How to install and use it is in
[`README.md`](README.md).

## Purpose & non-goals

A lore narrator for **World of Warcraft: Forever**, for one player on their
own PC. A small addon broadcasts the player's game state as coloured pixels, drawn
as a small compass on screen. A Python companion reads them, looks
up lore, quests and NPCs in a local SQLite database, asks a local llama.cpp
model, and streams the answer into a dark, tooltip-style panel drawn over the game.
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
| Signal | The 123 solid colour cells the addon draws to carry one frame: a compass (default) or a strip in a screen corner. |
| Compass | The signal drawn as a round bezel at the top of the screen, its cells set as gems, with a needle that follows the player's facing. |
| Strip | The signal drawn as one row of cells in a screen corner; the fallback style. |
| Frame | 87 bytes of game state plus a checksum. Layout in [`docs/spec/protocol.md`](docs/spec/protocol.md). |
| Mode | What the player asked for: Location, NPC chat or Inspect. |
| Trigger | A change in the frame's (counter, mode) pair. One trigger, one narration. |
| Lore entry | A row in the database's lore table: title, summary, full text and source URL, tied to a zone, subzone or NPC. |
| Seed lore | Short hand-written summaries in `data/seed/`, used where no wiki page was scraped. |
| Fact card | One line on what an entity is, up to 6 short sourced facts, mood words, notable people, a quest hook and source URLs. Hand-written for places and NPCs with wiki lore; built from Questie data for the rest. |
| Bio | The player's own character notes (`~/.wow-lorebook/bio.md`), added to every prompt. |
| Text model, vision model | The two `llama-server` endpoints. One VLM can serve both. |

## Design

```
WoW Forever client                       Player's PC
┌──────────────────────┐   screen    ┌──────────────────────────────────────┐
│ addon/WoWLorebook     │  pixels    │ companion/lorebook                    │
│  Core.lua  events,    │ ─────────▶ │  capture.py  find + decode the signal │
│            slash cmds │            │  app.py      trigger → mode → worker  │
│  Protocol.lua encoder │            │  context.py  pick facts → template    │
└──────────────────────┘            │  facts.py    fact cards               │
                                     │  llm.py      llama-server (streaming) │
data/lorebook.sqlite  ◀── db.py ──── │  ui/         overlays, quest log, bio │
  built by scripts/build_db.py       └──────────────────────────────────────┘
```

### Addon

- Loads on Forever (interface 16001) and Classic Era (11508), feature-detecting
  each API (see D-1).
- Draws the signal as a compass at the top centre (movable) or as a strip in
  a corner. It redraws on triggers, subzone changes, entering the world,
  display changes and slash commands, plus a 30-second heartbeat; `/lore live`
  redraws twice a second instead (see D-39). Cursor and position are read at
  trigger time. The frame has no parent, so it ignores UI scale and stays
  visible with the UI hidden.
- Slash commands: `/lore inspect | loc | npc` trigger a mode; `/lore show |
  hide | style compass|strip | move | reset | corner <c> | cell 1-4 | auto |
  live | status` manage the signal (`move` drags the compass; `corner` places
  the strip; the compass takes cell 2-4). `status` also shows the game's
  Gamma, Brightness and Contrast, for diagnosis only.
- Entering a new subzone fires Location on its own, at most once every 90
  seconds; asking again in the same subzone always fires (see D-8).
- A unit whose identity is a secret value sends NPC ID 0 and the
  `target hidden` flag (see D-9).

### Protocol

87 bytes, sync header, version nibble and CRC-16, drawn with four colour
levels per channel and calibration greys, so the game's video settings don't
matter (see D-38). A frame that fails the checksum is rejected, never
half-read. Full layout:
[`docs/spec/protocol.md`](docs/spec/protocol.md).

### Companion

- **Reader** looks for the signal in the configured corner, then on the whole
  monitor, and then reads only a small box around it with `mss` (default
  10 Hz), searching again when it is lost or moved. It calibrates from the
  signal's own greys and decodes frames.
- **Trigger detector** fires when (counter, mode) changes, ignoring the first
  frame after start.
- **Context builder** resolves the place (uiMapID, instance, subzone hash,
  position), picks facts from fact cards by a fixed priority, and fills a short
  prompt template per mode (see D-15, D-16). The model only turns the facts
  into prose; no wiki text goes in the prompt.
  - *Location:* subzone identity and up to 3 facts, up to 2 lines on quest
    objectives, givers or turn-ins within `location_radius`, the zone's
    identity and facts, then a hook. At most 8 facts, plus up to 3 mood words
    and one line of bio.
  - *NPC chat:* the NPC's card (up to 4 facts), up to 2 quest lines between
    them and the player, 2 quotes for voice, the last 2 exchanges with this
    NPC, and the player's line.
  - *Tidbit:* Location and NPC chat add at most one tidbit (Location gives up
    one fact for it). The picker takes the most obscure tidbit of the NPC and
    subzone (NPC chat) or the subzone and zone (Location), skipping text from
    the player's open quests and tidbits shown in the last `tidbit_memory`
    narrations; a tidbit counts as shown only when its narration is. Its
    source joins the narration's sources. See D-28 and
    [`docs/tidbits.md`](docs/tidbits.md) "Narration".
  - *Inspect:* up to 5 place facts with a tight and a wide screenshot crop,
    sent to the vision model.
  Every prompt asks for 2 or 3 short sentences (Inspect: 2).
- **Narration** (see D-17):
  - Each prompt carries a reply budget of 100 tokens; an endpoint's
    `max_tokens` can only lower it. Replies are trimmed back to the last whole
    sentence. Requests ask the chat template to turn thinking off; if the
    server streams thinking anyway, the request stops and the facts show.
  - Text narrations are cached in memory by their prompt (`cache_size`), so
    the same place with the same quests answers at once. Inspect is never
    cached.
  - Entering a new subzone narrates it in the background (`prewarm`) when
    nothing else is generating; asking for it while that runs shows the
    running narration instead of asking again.
  - If no reply has started after `fallback_seconds`, the picked facts show as
    plain bullet points until it does. If the model fails, the facts stay up
    with "The narrator is silent."
- **LLM client** talks to `llama-server`'s OpenAI-compatible API, streaming
  tokens (see D-7). Defaults: one server on port 8080 for both,
  running Gemma 4 E4B with `--reasoning off`; LFM3-Omni-2B is the light option
  (see D-25).
- **Overlays** (PyQt6): the narration panel is a dark, see-through panel at
  bottom centre above the action bars (`overlay_anchor`, `overlay_margin`):
  a round icon for the mode, a gold title with the zone beside it in grey,
  cream body text, and a credit line with the wiki pages and the recall key.
  Fonts are the bundled Cinzel and Alegreya (SIL OFL), or `font_title` and
  `font_body`; `overlay_style = "parchment"` gives the old parchment look
  (see D-32). Streamed text is redrawn at most every 50 ms. It fades in, streams, and stays
  `narrative_seconds` (default 30; 0 keeps it until dismissed) after it
  finishes; clicks pass through unless locked. The recall hotkey or tray item
  opens the journal, a parchment book in the screen centre: the last
  `history_size` narrations listed with their kind and how long ago, the
  chosen one with the facts it drew on (not the notes on the player's quests)
  and links to its wiki pages, and Older / Newer buttons. It takes clicks;
  Esc, its close button or the recall key close it (see D-35).
  Also a quest log, a bio editor and an NPC prompt box. Optional system-wide
  hotkeys via `pynput`.
- **Demo** (`--demo`) narrates a fixed Lakeshire state without the game and
  keeps running, with hotkeys and tray, until Quit or Ctrl+C; `--once` quits
  when the narration fades.
- **Benchmark** (`python -m lorebook.bench`) sends the real prompts for the
  demo states to a running `llama-server` and reports time to first token,
  total time, tokens per second and reply length per mode, cold and, with
  `--warm`, with llama-server's prompt cache on (see D-18, D-24).
- **Launcher** (`Lorebook.bat`, which runs `python -m lorebook.wizard`; see D-37): makes the
  companion's venv and installs it on first run, then a guided setup and a menu. Setup finds the
  database, `llama-server`, a `.gguf` model and its `mmproj` (searching only PATH, the download caches
  and a few named folders, never a whole drive), the monitor and the strip corner (where the reader looks first), and writes them to
  the config (`[server]` holds how to start `llama-server`). Start runs `llama-server` in the
  background with no window, waits for `/health`, then runs the companion in the launcher's window;
  leaving the launcher stops the server it started. When the server fails, the launcher reads its log
  and says what went wrong and the fix (out of GPU memory, port taken, model or projector didn't load,
  `--reasoning` unknown, no GPU). Output goes to `~/.wow-lorebook/logs/`, keeping the last 3 runs.
- **Diagnostics** (`python -m lorebook.doctor`, and the launcher's menu): each check reports OK, a
  warning or a failure with its fix: Python and packages, the config (unknown keys too), the
  database, the server files, the monitors, a timed test reply from the text model and an image
  reply from the vision model (thinking is a failure), and the signal. The signal check reads
  through the companion's own reader (`ScreenReader`); when it decodes it reports where the signal
  is, its greys as read and its margin, and saves an enlarged picture of it; when it can't, it saves
  the monitor at half size and says whether the signal is missing or there but failing its checksum. It also prints every setting marked where the config sets it,
  and zips the report, config, logs and pictures for debugging.
- A `monitor` that doesn't exist stops the companion and the bridge with a message naming the
  monitors there are, instead of crashing.
- Settings live in `~/.wow-lorebook/config.toml` (`--write-config` creates it; the launcher's setup
  writes it too).

### Data

- **Quests, NPCs, items, objects, zones** come from QuestieDB's own Forever
  export, at pinned revisions (see D-5). `scripts/fetch_sources.sh` fetches
  and exports them to `data/build/*.jsonl`.
- **Lore** comes from warcraft.wiki.gg article pages, scraped politely and
  cached (see D-6), with seed lore as the fallback. Sections about later
  expansions are dropped. Every lore row keeps its source URL, and the overlay
  credits the pages it used.
- **Fact cards** are written by hand from the cached wiki pages into
  `data/seed/fact_cards.json` and loaded into the `fact_cards` table at
  build time (see D-15). Each fact comes from the card's source pages; cards
  keep to Classic-era lore and leave out game mechanics; in zones that exist
  only in Forever, Forever's own content counts as in-world (see D-36). A card applies to
  every entity whose lore came from its main source page (or to the NPC IDs it
  lists). The file can also name source pages that don't match their entity;
  the build drops their lore. Entities without a card get one at query time:
  NPCs from their Questie record and the first sentences of their lore, places
  from the first sentences of their lore, quests from their objectives.
- **Tidbits** are short, sourced deep cuts in the `tidbits` table, tied to a
  zone, subzone or NPC, with an era and an obscurity of 1 to 3. A **public**
  build (`build_db.py`, the release) holds only tidbits from the wiki: every
  "In the RPG" section of a scraped page, and the hand-written wiki tidbits in
  `data/seed/tidbits.json`. A **local** build (`scripts/local_tidbits.py`, or
  `build_db.py --local`), made on the player's own machine, adds tidbits from
  Blizzard's game text: the hand-written ones drawn from it (kept out of git,
  in `data/local/tidbits.json`), and quotations picked from a pinned
  cmangos/classic-db dump. Wiki tidbits include **derivative** ones
  (`source_kind` `derivative`): our own extrapolation from cited pages,
  never new events, each naming its basis (see D-30). See D-27, D-28 and
  [`docs/tidbits.md`](docs/tidbits.md).
- **Game text** — Blizzard's own words — stays out of everything public: the
  repo, the release and any public build (see D-29). A public build has no
  quest log text (a quest's `text` is empty and its objectives carry
  generated labels such as "Slay Blackrock Outrunner"), no NPC speech
  (`quotes_json`) and no wiki sections that copy game text (Quotes, Gossip,
  On-click, Adventure Guide). A local build puts quest text, objective labels
  and NPC speech back from the dump. Names and titles of NPCs, quests, items
  and places are kept: they are how the game, Questie and the wiki identify
  things. A public build fails if any game text got in; the database records
  its mode in `meta`, and `python -m lorebook.ingest.tidbits --verify` checks
  it.
- **Coverage list:** `data/seed/coverage.json` names the zones that get wiki
  lore, grouped in sets (`prototype`, `test`), and the per-zone page limit for
  NPCs. Adding a zone is one entry there; `build_db.py --scrape` reads it
  (`--sets`, `--zones` narrow it). See D-20. What's covered, and the plan for
  the rest of the world, is in [`docs/coverage.md`](docs/coverage.md).
- In-game subzones Questie lacks are added as synthetic subzones so the
  strip's subzone hash still resolves: dungeon rooms from seed lore (see D-10)
  and city districts from the coverage list's `extra_subzones`, taken from the
  zone's wiki page. A synthetic subzone's ID comes from its parent and name, so
  one name can live in two zones (see D-22).
- **Resolution fixtures:** `companion/tests/fixtures/game_states.json` holds
  game states for every coverage zone and the zone, subzone and NPC each
  should resolve to. The tests run them against a slice of the real Questie
  data (`fixtures/world_slice`, cut by `scripts/make_fixture_slice.py`);
  `scripts/coverage.py` runs them against the built database and reports
  coverage counts (see D-21).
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
- **INV-5** — A database built as public holds no Blizzard game text: no
  game-text tidbit, quest log text, objective text or NPC speech; the build
  fails rather than write one (see D-27, D-29).

## Open questions

- Does the compass read correctly in game on a real Windows display, with
  the game's video settings away from their defaults? The old strip was read
  at 2560x1440 in Windowed (Fullscreen) once Gamma, Brightness and Contrast
  were reset; the compass is not yet checked in game.
- Keep the compass, go back to the strip, or try the top-centre bar
  ([`docs/mockups/signal-options.png`](docs/mockups/signal-options.png))?
  Reif to choose after trying it (see D-39).
- Do the Qt overlays stay on top and click-through over the game on Windows,
  and do the `pynput` hotkeys work while the game has focus?
- Do the synthetic city district names match `GetSubZoneText()` in game, and
  do the fixtures' uiMap IDs match what a Forever client sends in dungeons?
  Both come from the wiki and Questie, not from a client.
- What subzone text does a client report inside Scarlet Monastery's wings and
  Blackrock Depths? Questie lists no rooms for them.
- Onyxia's Lair is not in Questie's zone data, so it can't resolve. Is it in
  Forever's data under another name?
- When the zone is known but no subzone under it matches the hash, the
  resolver takes a same-named subzone from any zone (Undercity plus "Ruins of
  Lordaeron" gives Tirisfal's ruins). Keep that, or resolve to the zone alone?
- Fact cards skip Season of Discovery pages, but Forever includes some of that
  content (the wiki says the "Rift Away" chain is open to all classes there).
  Which Season of Discovery NPCs and places should get cards?
- The rest of the overlay design (protocol v2 for `/lore move`
  and stepping aside, tooltip lore line, quest log): the choices left are in
  [`docs/ui-design.md`](docs/ui-design.md) "Open questions".
- How should game-text tidbits be rewritten in our own words for the public
  build (D-27 leaves this for later)?
- Earlier commits on `main` still hold game text: the hand-written game-text
  tidbits in `data/seed/tidbits_sample.json` (#7) and `data/seed/tidbits.json`
  (#8), and one fact card's epitaph. Leave git history as it is, or rewrite
  it (D-29)?
