# WoW Lorebook Overlay

A lore narrator for **World of Warcraft: Forever**. A small addon broadcasts your game state as coloured
pixels, drawn as a small compass at the top of the screen. A Python companion reads them, looks up lore, quests and
NPCs in a local SQLite database, asks a local llama.cpp model, and streams the answer into a
dark, tooltip-style panel over the game. Everything runs on your own PC.

| Command | Mode | Model | What you get |
|---|---|---|---|
| `/lore loc` | Location | text | The place you're in: look, mood, history, and a hint if a quest objective is close |
| `/lore npc` | NPC chat | text | Talk to your target in character; it remembers the last few lines per NPC |
| `/lore inspect` | Inspect | vision | What's under your mouse cursor, from a screenshot crop plus the zone's lore |

Location also fires on its own when you enter a new subzone, at most once every 90 seconds.

> **Status:** built and tested offline (Lua tests against a mocked WoW API, Python tests against a
> stand-in model server). Not yet tried in game or with a real model; see `SPEC.md` "Open questions".

## How this repo works

- [`SPEC.md`](SPEC.md) is the design: what to build. The signal format is in
  [`docs/spec/protocol.md`](docs/spec/protocol.md).
- [`DECISIONS.md`](DECISIONS.md) records what was decided, and why.
- [`AGENTS.md`](AGENTS.md) is how work is done — read it first.
- Changes commit straight to `main` once `check` passes locally.

```
addon/WoWLorebook/      Lua addon (Protocol.lua encoder, Core.lua events, compass/strip, slash commands)
addon/tests/            Lua 5.1 tests against a mocked WoW API
companion/lorebook/     Python companion (decoder, database, prompts, llama.cpp client, PyQt6 overlays)
companion/tests/        pytest suite, including a Lua -> pixels -> Python round trip
data/seed/              Short hand-written fallback lore (replaced by wiki pages where they exist)
Lorebook.bat            Windows launcher: setup, start, checks and debug tools (lorebook.wizard)
scripts/                check.sh, fetch_sources.sh, export_questie.lua, build_db.py
```

## Getting started (development)

Needs Python 3.11+ and Lua 5.1.

```bash
sudo apt-get install lua5.1          # or any Lua 5.1 / LuaJIT on PATH
pip install -e "./companion[dev]"
scripts/check.sh                     # addon tests, then the companion's pytest suite
```

The Python suite runs headless (`QT_QPA_PLATFORM=offscreen`) and covers the protocol, frames made by
the Lua addon decoded from rendered pixels (compass and strip, every cell size, and through simulated
Gamma, Brightness and Contrast changes), the database build,
robots.txt handling, prompt assembly for each mode, the llama.cpp client against the stand-in server,
the overlays, and the trigger pipeline from signal to narration.

## Install and play

### 1. Install the addon

1. Copy the folder `addon/WoWLorebook` into the Forever client's `Interface\AddOns` folder (the same
   place Questie goes). The `.toc` declares interface 16001 (Forever) and 11508 (Classic Era).
2. Start the game and enable **WoW Lorebook** on the character screen.
3. Use **Windowed (Fullscreen)** display mode. Exclusive fullscreen hides other windows, so the
   overlays won't show.
4. The game's own Gamma, Brightness and Contrast can be anything: the reader calibrates from greys the
   addon draws. Very strong whole-screen filters (Windows HDR, colour filters, heavy vendor "vibrance")
   can still squash the colours; turn them off if the signal won't decode.

Make three macros and put them on keys:

```
/lore inspect
/lore loc
/lore npc
```

For Inspect, hover the mouse over what you want described and press the key. The cursor position at
that moment goes into the signal.

The signal is a small compass at the top centre of the screen; its gems carry the data and its needle
follows your facing. It changes only when something happens (a trigger, a new subzone, every 30
seconds otherwise), so it stays still while you play.

Other commands: `/lore show`, `/lore hide`, `/lore move` (drag the compass; again to lock it),
`/lore reset` (put it back), `/lore style compass|strip` (strip = the old row of pixels in a corner),
`/lore corner topleft|topright|bottomleft|bottomright` (for the strip), `/lore cell 2-4` (cell size in
physical pixels, default 2; the strip also takes 1), `/lore live` (redraw twice a second), `/lore auto`
(toggle automatic Location), `/lore status`.

### 2. Set up and start with the launcher

Double-click **`Lorebook.bat`** in this repo's folder. The first time, it makes the companion's Python
environment and installs its packages (you need [Python 3.11 or newer](https://www.python.org/downloads/)
with "Add python.exe to PATH" ticked), then walks you through setup:

1. **Lore database:** finds `data/lorebook.sqlite`, or tells you where to get it.
2. **llama-server:** finds `llama-server.exe` (on PATH, in llama.cpp's and Hugging Face's download
   folders, and in folders such as `dev`, `llama.cpp`, `models` or `AI` in your user folder or at the top
   of a drive), or you paste its path or browse for it. Or skip it and start llama-server yourself.
3. **Model:** lists the `.gguf` models it finds, Gemma 4 E4B first, and pairs the model with its
   vision projector (`mmproj`). GPU layers, context size and port can be changed here too.
4. **Screen:** picks the monitor the game is on (on its own when there's one) and the strip's corner (the compass is found anywhere).

It saves all of that in `%USERPROFILE%\.wow-lorebook\config.toml`, then shows a menu. Double-click
`Lorebook.bat` any time later and press Enter to start:

| Menu item | What it does |
|---|---|
| Start the narrator | Starts llama-server in the background (no extra window), waits until the model has loaded, then starts the companion. Leaving the launcher stops llama-server. |
| Check everything | Python and packages, the settings file, the database, the llama-server files, the monitors, and a test reply from the text and vision models. Each problem comes with the fix. |
| Test the signal | Counts down while you switch to the game, reads the compass or strip the way the companion does, and saves a picture: the signal enlarged when it decodes, the monitor when it doesn't, with what's wrong. Then it can show the signal live. |
| Try a demo narration | Narrates Lakeshire with no game, to check the model and the overlay. |
| Run setup again | Change any answer; the old settings are kept as `config.toml.bak`. |
| Show settings and log folder | Every setting, marked where `config.toml` sets it. |
| Make a debug report (zip) | The checks, your settings, the recent logs and signal pictures in one zip, to share when something's wrong. |
| Stop a llama-server left running | For one left behind after the launcher window was closed. |

`Lorebook.bat start`, `check`, `strip`, `demo`, `setup` and `stop` do one item straight away, so a
desktop shortcut to `Lorebook.bat start` starts the narrator in one click. Logs go to
`%USERPROFILE%\.wow-lorebook\logs\` (`llama-server.log`, `companion.log`; the last three runs of
each are kept), with the check reports and signal pictures.

The same diagnostics run from a terminal with `python -m lorebook.doctor` (`--strip`, `--strip-only`,
`--model`, `--config-dump`, `--bundle`).

The rest of this section is the same setup by hand, and what each part does.

### 3. Install the companion (by hand)

Python 3.11 or newer, on the PC that runs the game.

```
cd companion
python -m venv .venv
.venv\Scripts\activate            # Windows (source .venv/bin/activate elsewhere)
pip install -e ".[hotkeys,dev]"
```

`hotkeys` installs `pynput` for system-wide hotkeys. Without it, use the tray icon's menu.

Then download the lore database: get `lorebook.sqlite` from the
[latest `db-` release](https://github.com/bardic-inspiration/wow-lorebook/releases) and save it as
`data/lorebook.sqlite` in this repo (or point `db_path` in the config at it). To build it yourself
instead, see [Rebuild the database](#rebuild-the-database).

The release holds no text from the game itself: tidbits come from the wiki only, quests have no
log text and NPCs no speech. To add those back with the deep cuts quoted from the game's own text
(quest completion text, books, NPC gossip), make a local build on your machine from the repo root:

```
python scripts/local_tidbits.py --out data/lorebook-local.sqlite
```

The first run downloads a pinned 13 MB copy of the game text from
[cmangos/classic-db](https://github.com/cmangos/classic-db) and checks it; it takes about ten
seconds. Then point `db_path` at `data/lorebook-local.sqlite` (or leave out `--out` to change
`data/lorebook.sqlite` in place). If you have the hand-written game-text tidbits, put them in
`data/local/tidbits.json` first (git ignores that folder). That text is Blizzard's: keep a local build to yourself and don't
publish it. See [`docs/tidbits.md`](docs/tidbits.md).

Check that the signal decodes before anything else:

```
python -m lorebook.bridge --info
```

You should see where it found the compass, the four greys as read and a margin (1.0 is perfect; it
reads down to about 0.3), then a line of map, position, subzone and quest data, and
`>>> TRIGGER LOCATION` when you type `/lore loc`. `--save signal.png` saves what the reader sees.
If it says the signal isn't found, check that the compass shows (`/lore show`), the monitor
(`--monitor`) and the colour filters above, or try `/lore cell 3`.

### 4. Set up the local models (by hand)

The companion talks to llama.cpp's `llama-server` through its OpenAI-compatible API. By default it
expects one server on port 8080 that answers both text and vision.

The default model is **Gemma 4 E4B** (Q4_0 GGUF with its `mmproj` projector), started with thinking
off. **LFM3-Omni-2B** is the light option: twice the tokens per second and a little less VRAM, with
plainer prose. Prompts are short (a few hundred tokens), so a 2048 context is enough and leaves more
VRAM for the game.

```
llama-server -m path\to\gemma-4-E4B-it-Q4_0.gguf --mmproj path\to\mmproj.gguf --port 8080 -c 2048 --parallel 1 -ngl 99 --reasoning off
llama-server -m path\to\LFM3-Omni-2B.gguf --mmproj path\to\mmproj.gguf --port 8080 -c 2048 --parallel 1 -ngl 99   # light option
```

To run text and vision as two servers instead, set the `[vision]` URL in the config to the second one.

Recent llama.cpp builds can also fetch a model and its projector for you with
`llama-server -hf <user>/<repo>`. `-ngl 99` puts every layer on the GPU; lower it if you run out of
VRAM.

Models tried so far, on an RTX 3070 Laptop GPU (8 GB) with the llama.cpp b13361 Vulkan build, one
server for text and vision, `-c 2048 --parallel 1 -ngl 99`. Times are medians of 3 cold runs (first
token / total); GPU memory is what `nvidia-smi` showed in use.

| Model | location | npc | npc-greet | inspect | Speed | GPU memory |
|---|---|---|---|---|---|---|
| LFM3-Omni-2B Q8 | 0.10 / 1.12 s | 0.10 / 0.29 s | 0.08 / 0.38 s | 0.39 / 0.92 s | ~150 tok/s | ~5.2 GB |
| Gemma 4 E4B Q4_0, `--reasoning off` | 0.14 / 1.10 s | 0.13 / 0.71 s | 0.12 / 0.64 s | 0.39 / 0.88 s | ~75–80 tok/s | ~5.5 GB |

The 4B kept closer to the facts (about 61 words on location) and wrote better NPC lines; the 2B wrote
154 words on location in that run, because an older `config.toml` raised its reply cap to 400 tokens.
Narration prompts now set their own 100-token budget, and `max_tokens` in the config can only lower
it.

**Thinking models** (Gemma 4, Qwen 3 and others) must not think before they answer: the thinking uses
up the reply budget, and the narration comes out late or blank. The companion asks the chat template
to turn thinking off; if the server thinks anyway, the companion stops at once and shows the facts
with "The narrator is silent." That's why Gemma 4 is started with `--reasoning off` above.

WoW Classic itself uses one to two GB of VRAM, so leave room for it on an 8 GB laptop card.

#### Benchmark a model

With `llama-server` running, time each mode with the real prompts:

```
python -m lorebook.bench --label gemma4-e4b --warm
```

It runs each mode (`location`, `npc`, `npc-greet`, `inspect`) three times and prints the median time
to first token, total time, tokens per second and words, then one sample reply per mode. Run it again
with the light model loaded and `--label lfm-2b` to compare. `--url` and `--vision-url` point it at
other servers. `--json out.json` saves the runs;
`--modes location npc` picks modes; `--runs 5` changes the count.

Plain runs are cold: llama-server's prompt cache is turned off, as for a place it hasn't seen. Add
`--warm` to also time each text mode with the cache on, after one priming request (rows marked
`+warm`), as for a place it has just narrated. A repeat of the exact same narration never reaches the
model: the companion answers it from its own cache.

Then:

```
python -m lorebook.app --write-config     # writes ~/.wow-lorebook/config.toml, edit the URLs if needed
python -m lorebook.app --check            # database stats, and a one-word test reply from each model
python -m lorebook.app --demo location    # narrates Lakeshire, no game needed; Ctrl+C or Quit to stop
python -m lorebook.app --demo npc --say "What troubles Lakeshire?"
python -m lorebook.app --demo inspect     # sends a synthetic screenshot to the vision model
```

To see the overlays before any model is set up, start the stand-in server in a second terminal:
`python -m lorebook.mockllm --port 8080`. It streams a canned paragraph for every request.

The demo keeps running after the narration fades, with the tray and hotkeys, so you can open it
again in the journal with `Ctrl+Alt+R`. Add `--once` to quit when it fades.

### 5. Play

Start it from the launcher, or by hand with:

```
python -m lorebook.app
```

- A tray icon appears. Its menu has Lorebook journal, Quest log, Edit bio, Lock / unlock
  narration, Dismiss and Quit.
- **Narration overlay:** a dark panel at bottom centre, above your action bars. It fades in, shows two or three sentences, then fades out 30 seconds after it
  finishes (`narrative_seconds`; 0 keeps it up until you dismiss it). Mouse clicks pass through it
  to the game. **Lock** makes it stay up and catch the mouse so you can scroll; lock again to release.
- **Journal:** `Ctrl+Alt+R` (or Lorebook journal in the tray) opens a book of the last 10 narrations,
  each with the facts it drew on and links to its wiki pages. Click an entry or use Older / Newer;
  Esc or `Ctrl+Alt+R` closes it.
- **Speed:** the same place with the same quests answers at once from a cache, and a new subzone is
  narrated in the background as you walk in. If the model hasn't started after 6 seconds, the facts
  show as bullet points until it does; if it fails, they stay up.
- **NPC chat:** a small box asks what you say. Enter speaks; an empty line just greets them. The box
  takes keyboard focus from the game while it's open.
- **Quest log:** your active quests with objectives, marking any whose giver, turn-in or objective is
  near you.
- **Character bio:** `~/.wow-lorebook/bio.md` goes into every prompt. Edit it from the tray or the bio
  hotkey. The untouched template is ignored.

Default hotkeys (with `pynput` installed): `Ctrl+Alt+R` recall, `Ctrl+Alt+L` lock, `Ctrl+Alt+D`
dismiss, `Ctrl+Alt+Q` quest log, `Ctrl+Alt+B` bio. Change them in `config.toml`.

#### Settings (`~/.wow-lorebook/config.toml`)

| Key | Default | Meaning |
|---|---|---|
| `db_path` | `data/lorebook.sqlite` in this repo | Lore database |
| `bio_path` | `~/.wow-lorebook/bio.md` | Character bio |
| `corner`, `monitor`, `poll_hz` | `topleft`, `1`, `10` | Where to look first, which monitor, how often to read |
| `[text]`, `[vision]` | `url`, `model`, `max_tokens` (100), `temperature` (0.7), `timeout` | llama-server endpoints |
| `narrative_seconds` | `30` | How long a finished narration stays up when unlocked; 0 = until dismissed |
| `history_size` | `10` | Narrations kept in the journal |
| `tidbit_memory` | `20` | A tidbit isn't used again for this many narrations |
| `tidbits_seen_path` | `~/.wow-lorebook/tidbits_seen.json` | Where the recently shown tidbits are kept |
| `fallback_seconds` | `6` | Show the facts if no reply has started by then |
| `prewarm` | `true` | Narrate a new subzone in the background |
| `cache_size` | `64` | Narrations kept in the in-memory cache |
| `overlay_style` | `dark` | `dark` panel, or the older `parchment` |
| `overlay_width`, `overlay_anchor`, `font_size` | `520`, `bottomcenter`, `16` | Overlay size, spot (`bottomcenter`, `topcenter` or a corner) and text size |
| `overlay_margin` | `-1` | Pixels from the screen edge; `-1` clears the action bars at centre, 24 at corners |
| `font_title`, `font_body` | bundled Cinzel, Alegreya | A `.ttf`/`.otf` path or an installed font family |
| `location_radius` | `6` | "Near you" distance, in percent of the zone map |
| `auto_location_cooldown` | `90` | Seconds between automatic Location narrations |
| `save_screenshots` | `false` | Keep Inspect crops in `~/.wow-lorebook/inspect/` |
| `[server]` | `exe`, `model`, `mmproj`, `port` (8080), `ctx` (2048), `gpu_layers` (99), `reasoning_off` (true), `extra_args` | How the launcher starts llama-server; setup fills these in |
| `hotkey_*` | see above | pynput hotkey strings |

## Rebuild the database

The released `lorebook.sqlite` covers every Forever quest, NPC, item and object, plus wiki lore
and fact cards for the 75 zones and dungeons in `data/seed/coverage.json` (see
[`docs/coverage.md`](docs/coverage.md)). Fact cards live in
`data/seed/fact_cards.json`; the build loads them and reports any it can't match. To rebuild it, or to add lore for more zones:

```
bash scripts/fetch_sources.sh        # once: clones pinned Questie + QuestieDB, runs QuestieDB's
                                     # Forever export, converts it to data/build/*.jsonl
python scripts/build_db.py                   # Questie data + zones + seed lore + fact cards
python scripts/build_db.py --scrape          # + wiki lore for every zone in data/seed/coverage.json
python scripts/build_db.py --scrape --sets prototype                 # only some sets of that list
python scripts/build_db.py --scrape --zones "Duskwood" "Wetlands"    # or other zones
python scripts/coverage.py                   # what has lore and cards; fixtures against the database
python scripts/build_db.py --scrape --local  # a local build: adds tidbits from the game text
```

A build without `--local` is public: its tidbits come from the wiki only, it leaves out quest log
text and NPC speech, and the build stops if any game text got in. Check a database before you share it:

```
cd companion && python -m lorebook.ingest.tidbits --verify ../data/lorebook.sqlite --public
```

Scraped pages are cached in `data/wiki-cache/`. To add a zone for good, follow
[`docs/coverage.md`](docs/coverage.md) "Adding a zone".

`fetch_sources.sh` needs bash, git and a Lua interpreter (Git Bash or WSL on Windows; it falls back
to the Lua binary that ships in QuestieDB's `tools/`). The pinned revisions are recorded in
`data/build/sources.json` and in the database's `meta` table.

The scraper follows the wiki's robots.txt. warcraft.wiki.gg blocks its `api.php` for all automated
clients, so the scraper reads ordinary article pages (`/wiki/<Title>`), which robots.txt allows. It
waits 1.5 seconds between requests, caches every page, and stores each entry's page URL. Sections
about later expansions are dropped, because Forever's world is still in the Classic era.

## Licences and terms

- **Code** is MIT — see [`LICENSE`](LICENSE).
- **Questie and QuestieDB are GPL-3.0.** The generated `data/build/` files and the quest, NPC, item
  and object tables in `lorebook.sqlite` are derived from them, so they are GPL-3.0 too. Their source
  is the pinned upstream revisions in `scripts/fetch_sources.sh`.
- **Wiki lore is CC BY-SA 3.0**, from [warcraft.wiki.gg](https://warcraft.wiki.gg). The lore tables in
  `lorebook.sqlite` and the summaries in `data/seed/` are derived from it and are shared under the same
  licence. Every lore row keeps its page URL, and the overlay credits the pages it used. The wiki's
  robots.txt says `ai-train=no`, and nothing here trains a model; lore is only looked up at play time.
  Scraped wiki pages themselves are not kept in this repo.
- **Game text** (quest text, books, NPC gossip) is Blizzard's. Local builds quote it from
  [cmangos/classic-db](https://github.com/cmangos/classic-db) (database GPL-3.0) on your own machine;
  this repo and the released `lorebook.sqlite` leave it out, apart from the names and titles of
  NPCs, quests, items and places.
- **Game terms:** the addon only reads game state and draws pixels, and the companion never sends
  input to the game. Still, broadcasting game state to an outside program through the screen is a grey
  area under Blizzard's terms. Use it at your own judgement.
- World of Warcraft is a trademark of Blizzard Entertainment. This project is not affiliated with or
  endorsed by Blizzard.
