# WoW Lorebook Overlay — Specification

`status: current`

The design document: **what to build**, in the present tense. Why things are
the way they are lives in [`DECISIONS.md`](DECISIONS.md); how the spec got
here lives in git (`git log -- SPEC.md`). How to install and use it is in
[`README.md`](README.md).

## Purpose & non-goals

A lore narrator for **World of Warcraft: Forever**, for one player on their
own PC. A small addon broadcasts the player's game state as coloured pixels, drawn
as a small compass on screen with three buttons under it. A Python companion reads
them, picks lore written ahead of time from a library in a local SQLite database
(snippets filed by place, creature, plant, object, person and topic), and shows it at
once in a dark, tooltip-style panel drawn over the game. A local llama.cpp model is
asked only one thing: what an Inspect points at, when the game doesn't say. Everything
runs locally; nothing goes to an online model.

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
| Mode | What the player asked for: Location, NPC or Inspect. |
| Trigger | A change in the frame's (counter, mode) pair. One trigger, one narration. |
| Lore entry | A row in the database's lore table: title, summary, full text and source URL, tied to a zone, subzone or NPC. |
| Seed lore | Short hand-written summaries in `data/seed/`, used where no wiki page was scraped. |
| Lore library | Entities and the snippets written about them, one folder per zone in `data/lore/`, and the resolver that picks a snippet for a query. See [`docs/lore-library.md`](docs/lore-library.md). |
| Entity | One thing a player can meet or ask about: a place, a kind of creature, a plant, an object, a person, a group or a topic, in a tree with links between. |
| Snippet | Two or three sentences of sourced lore about one entity, from one angle (a facet), with an obscurity of 1 to 3. |
| Inspect query | The model's one job: given the place, the hovered name or the screenshot crops, and the entities that could be here, a JSON object naming what the cursor is on, held to a schema. |
| Hover hash | The low 24 bits of the CRC-32 of the name the cursor is on, sent with every Inspect. |
| Fact card | One line on what an entity is, up to 6 short sourced facts, mood words, notable people, a quest hook and source URLs. Shown, with tidbits, in zones the library doesn't cover yet. |
| Bio | The player's own character notes (`~/.wow-lorebook/bio.md`), kept by the bio editor; no narration uses it since D-40. |
| Text model, vision model | The two `llama-server` endpoints. One VLM can serve both. |

## Design

```
WoW Forever client                       Player's PC
┌──────────────────────┐   screen    ┌──────────────────────────────────────┐
│ addon/WoWLorebook     │  pixels    │ companion/lorebook                    │
│  Core.lua  events,    │ ─────────▶ │  capture.py  find + decode the signal │
│   buttons, bindings,  │            │  app.py      trigger → mode → narrate │
│   slash cmds, hover   │            │  context.py  narrations per mode      │
│  Protocol.lua encoder │            │  library.py  entities, snippets, pick │
└──────────────────────┘            │  inspectq.py the inspect query (JSON) │
                                     │  llm.py      llama-server client      │
data/lorebook.sqlite  ◀── db.py ──── │  ui/         overlays, quest log, bio │
  built by scripts/build_db.py       └──────────────────────────────────────┘
  from data/lore/ and the rest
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
- Three buttons under the compass (in strip style, at the top centre) trigger
  the modes: Location and NPC at once; Inspect arms itself and fires on the next
  creature or object the cursor rests on, or on the cursor resting on the world
  for a second, within 8 seconds (see D-42). Key bindings (Key Bindings >
  AddOns > WoW Lorebook, from `Bindings.xml`) trigger each mode directly;
  Inspect's binding reads what is under the cursor at once.
- At an Inspect the addon reads what the cursor is on: a creature's NPC ID and
  name, or a world object's tooltip name, sent as the hover hash (see D-41).
- Slash commands: `/lore inspect | loc | npc` trigger a mode; `/lore show |
  hide | buttons | style compass|strip | move | reset | corner <c> | cell 1-4 | auto |
  live | status` manage the signal (`buttons` shows or hides the buttons) (`move` drags the compass; `corner` places
  the strip; the compass takes cell 2-4). `status` also shows the game's
  Gamma, Brightness and Contrast, for diagnosis only.
- Entering a new subzone fires Location on its own, at most once every 90
  seconds; asking again in the same subzone always fires (see D-8).
- A unit whose identity is a secret value sends NPC ID 0 and the
  `target hidden` flag (see D-9).

### Protocol

87 bytes (version 2: 19 quests and the hover hash; version 1 frames still
decode), sync header, version nibble and CRC-16, drawn with four colour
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
- **Narrator** resolves the place (uiMapID, instance, subzone hash, position)
  and answers each trigger from the lore library at once, with no model call
  (see D-40; [`docs/lore-library.md`](docs/lore-library.md) has the schema and
  the resolver):
  - *Location:* a snippet about the subzone (or the nearest broader place),
    preferring history, legend and geography; an aside from another facet,
    taken only from the place, what names it or what is linked to it, and never
    a repeat; and one line on a quest of the player's close by
    (`location_radius`).
  - *NPC:* a snippet about the entity that lists the NPC, preferring faction,
    history and rumour.
  - *Inspect:* the hovered creature (or, with nothing hovered, the target) and
    the hovered name are looked up in the library first. Anything else goes
    through the inspect query, then the resolver.
  - The resolver walks from the most specific snippets out (the entity, what
    names it, what is linked to it, broader entities, things of the same kind
    here, the place) and takes the first not on the seen list, by facet, then
    obscurity, then age. Snippets and tidbits shown in the last
    `tidbit_memory` narrations are not picked again while anything fresh is
    left; the seen list is kept in `tidbits_seen_path`.
  - Zones the library doesn't cover yet show their most obscure unseen tidbit,
    else their fact card's first lines (see [`docs/tidbits.md`](docs/tidbits.md)).
- **Inspect query** (see D-40): when the library can't name what the cursor is
  on, the model gets the place, the name the game gave (text model) or a tight
  and a wide screenshot crop (vision model), and the entities that could be
  here, and answers with a JSON object (subject, kind, facets, a few words on
  what it is) held to a schema through `response_format`; 80 tokens, thinking
  off. A failure, or no answer in `inspect_timeout` seconds, shows the place's
  lore with a note. Zones without a library skip it.
- **LLM client** talks to `llama-server`'s OpenAI-compatible API (see D-7).
  Defaults: one server on port 8080 for both, running Gemma 4 E4B with
  `--reasoning off`; LFM3-Omni-2B is the light option (see D-25).
- **Overlays** (PyQt6): the narration panel is a dark, see-through panel at
  bottom centre above the action bars (`overlay_anchor`, `overlay_margin`):
  a round icon for the mode, a gold title with the zone beside it in grey,
  cream body text, and a credit line with the wiki pages and the recall key.
  Fonts are the bundled Cinzel and Alegreya (SIL OFL), or `font_title` and
  `font_body`; `overlay_style = "parchment"` gives the old parchment look
  (see D-32). It fades in and stays
  `narrative_seconds` (default 30; 0 keeps it until dismissed); clicks pass through unless locked. The recall hotkey or tray item
  opens the journal, a parchment book in the screen centre: the last
  `history_size` narrations listed with their kind and how long ago, the
  chosen one with what a derivative snippet rests on and links to its wiki pages, and Older / Newer buttons. It takes clicks;
  Esc, its close button or the recall key close it (see D-35).
  Also a quest log and a bio editor. Optional system-wide
  hotkeys via `pynput`.
- **Demo** (`--demo location|npc|inspect|look`) narrates a fixed Stranglethorn
  state without the game (Nesingwary's Expedition; Hemet Nesingwary; a hovered
  Kingsblood; scenery for the vision query) and keeps running, with hotkeys and
  tray, until Quit or Ctrl+C; `--once` quits when the narration fades.
- **Benchmark** (`python -m lorebook.bench`) times the library narrations for
  the demo states and sends the real inspect queries (named and by screenshot)
  to a running `llama-server`, reporting time to first token, total time and
  tokens per second, cold and, with `--warm`, with llama-server's prompt cache
  on (see D-18, D-24).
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
- **Lore library** (`data/lore/<zone>/`): entities and snippets written by
  hand from cited wiki pages, in our own words, Classic-era, never game text;
  derivative snippets name their basis (see D-30, D-40). The build loads it,
  resolves NPC names to IDs (in the zone first) and place names to area IDs,
  hashes every entity name, alias and NPC name for the hover lookup, and hashes
  every NPC and object name into `hover_names`. It stops on any broken entry;
  unresolved NPC names are warnings. Stranglethorn Vale is the pilot. Format,
  resolver and writing rules: [`docs/lore-library.md`](docs/lore-library.md).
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
  game-text tidbit, library snippet, quest log text, objective text or NPC
  speech; the build fails rather than write one (see D-27, D-29).

## Open questions

- Do the buttons under the compass, the key bindings and the hover reading
  (mouseover and world-object tooltips) work in Forever? None is checked in a
  client yet; the button icons are the game's own (`INV_Misc_Map_01`,
  `GossipGossipIcon`, `INV_Misc_Spyglass_02`).
- The bio is no longer used in any narration (D-40). Keep the bio editor for a
  later use, or remove it?
- Talking to an NPC (a typed line answered by the model) is gone with D-40.
  Bring back a conversation mode later, or leave NPC as lore only?
- Which zone does the library take next, and in what order after it?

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
