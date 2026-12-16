# WoW Lorebook Overlay

A lore narrator for **World of Warcraft: Forever**. A small addon broadcasts your game state as a strip
of coloured pixels in a screen corner. A Python companion reads that strip, looks up lore, quests and
NPCs in a local SQLite database, asks a local llama.cpp model, and streams the answer into a
parchment overlay over the game. Everything runs on your own PC.

| Command | Mode | Model | What you get |
|---|---|---|---|
| `/lore loc` | Location | text | The place you're in: look, mood, history, and a hint if a quest objective is close |
| `/lore npc` | NPC chat | text | Talk to your target in character; it remembers the last few lines per NPC |
| `/lore inspect` | Inspect | vision | What's under your mouse cursor, from a screenshot crop plus the zone's lore |

Location also fires on its own when you enter a new subzone, at most once every 90 seconds.

> **Status:** built and tested offline (Lua tests against a mocked WoW API, Python tests against a
> stand-in model server). Not yet tried in game or with a real model; see `SPEC.md` "Open questions".

## How this repo works

- [`SPEC.md`](SPEC.md) is the design: what to build. The strip format is in
  [`docs/spec/protocol.md`](docs/spec/protocol.md).
- [`DECISIONS.md`](DECISIONS.md) records what was decided, and why.
- [`AGENTS.md`](AGENTS.md) is how work is done — read it first.
- Changes commit straight to `main` once `check` passes locally.

```
addon/WoWLorebook/      Lua addon (Protocol.lua encoder, Core.lua events, strip, slash commands)
addon/tests/            Lua 5.1 tests against a mocked WoW API
companion/lorebook/     Python companion (decoder, database, prompts, llama.cpp client, PyQt6 overlays)
companion/tests/        pytest suite, including a Lua -> pixels -> Python round trip
data/seed/              Short hand-written fallback lore (replaced by wiki pages where they exist)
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
the Lua addon decoded from rendered pixels at cell sizes 1 to 4 in every corner, the database build,
robots.txt handling, prompt assembly for each mode, the llama.cpp client against the stand-in server,
the overlays, and the trigger pipeline from strip to narration.

## Install and play

### 1. Install the addon

1. Copy the folder `addon/WoWLorebook` into the Forever client's `Interface\AddOns` folder (the same
   place Questie goes). The `.toc` declares interface 16001 (Forever) and 11508 (Classic Era).
2. Start the game and enable **WoW Lorebook** on the character screen.
3. Use **Windowed (Fullscreen)** display mode. Exclusive fullscreen hides other windows, so the
   overlays won't show.
4. Turn off anything that shifts colours on the whole screen: Windows HDR, Night light, colour filters,
   and vendor "vibrance" settings. The strip's checksum fails if pixel colours change.

Make three macros and put them on keys:

```
/lore inspect
/lore loc
/lore npc
```

For Inspect, hover the mouse over what you want described and press the key. The cursor position at
that moment goes into the strip.

Other commands: `/lore show`, `/lore hide`, `/lore corner topleft|topright|bottomleft|bottomright`,
`/lore cell 1-4` (cell size in physical pixels, default 2), `/lore auto` (toggle automatic Location),
`/lore status`.

### 2. Install the companion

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

Check that the strip decodes before anything else:

```
python -m lorebook.bridge --corner topleft
```

You should see a line of map, position, subzone and quest data that changes as you move, and
`>>> TRIGGER LOCATION` when you type `/lore loc`. If it says it's waiting for the strip, check the
corner (`/lore corner` in game, `--corner` here) and the colour settings above, or try `/lore cell 3`.

### 3. Set up the local models

The companion talks to llama.cpp's `llama-server` through its OpenAI-compatible API. By default it
expects text on port 8080 and vision on port 8081.

Text model, any instruct GGUF:

```
llama-server -m path\to\text-model.gguf --port 8080 -c 8192 -ngl 99
```

Vision model, a VLM GGUF together with its matching multimodal projector:

```
llama-server -m path\to\vision-model.gguf --mmproj path\to\mmproj.gguf --port 8081 -c 8192 -ngl 99
```

One VLM can serve both modes. Run only the second command and point both endpoints at port 8081 in the
config. Recent llama.cpp builds can also fetch a model and its projector for you with
`llama-server -hf <user>/<repo>`. `-ngl 99` puts every layer on the GPU; lower it if you run out of
VRAM.

Then:

```
python -m lorebook.app --write-config     # writes ~/.wow-lorebook/config.toml, edit the URLs if needed
python -m lorebook.app --check            # database stats, and a one-word test reply from each model
python -m lorebook.app --demo location    # narrates Lakeshire once, no game needed
python -m lorebook.app --demo npc --say "What troubles Lakeshire?"
python -m lorebook.app --demo inspect     # sends a synthetic screenshot to the vision model
```

To see the overlays before any model is set up, start the stand-in server in a second terminal:
`python -m lorebook.mockllm --port 8080`. It streams a canned paragraph for every request.

### 4. Play

```
python -m lorebook.app
```

- A tray icon appears. Its menu has Quest log, Edit bio, Lock / unlock narration, Dismiss and Quit.
- **Narration overlay:** fades in, streams the answer, then fades out 25 seconds after it finishes.
  Mouse clicks pass through it to the game. **Lock** makes it stay up and catch the mouse so you can
  scroll; lock again to release.
- **NPC chat:** a small box asks what you say. Enter speaks; an empty line just greets them. The box
  takes keyboard focus from the game while it's open.
- **Quest log:** your active quests with objectives, marking any whose giver, turn-in or objective is
  near you.
- **Character bio:** `~/.wow-lorebook/bio.md` goes into every prompt. Edit it from the tray or the bio
  hotkey. The untouched template is ignored.

Default hotkeys (with `pynput` installed): `Ctrl+Alt+L` lock, `Ctrl+Alt+D` dismiss, `Ctrl+Alt+Q`
quest log, `Ctrl+Alt+B` bio. Change them in `config.toml`.

#### Settings (`~/.wow-lorebook/config.toml`)

| Key | Default | Meaning |
|---|---|---|
| `db_path` | `data/lorebook.sqlite` in this repo | Lore database |
| `bio_path` | `~/.wow-lorebook/bio.md` | Character bio |
| `corner`, `monitor`, `poll_hz` | `topleft`, `1`, `10` | Where and how often to read the strip |
| `[text]`, `[vision]` | `url`, `model`, `max_tokens`, `temperature`, `timeout` | llama-server endpoints |
| `narrative_seconds` | `25` | How long a finished narration stays up when unlocked |
| `overlay_width`, `overlay_anchor`, `font_size` | `560`, `bottomright`, `15` | Overlay look |
| `location_radius` | `6` | "Near you" distance, in percent of the zone map |
| `auto_location_cooldown` | `90` | Seconds between automatic Location narrations |
| `save_screenshots` | `false` | Keep Inspect crops in `~/.wow-lorebook/inspect/` |
| `hotkey_*` | see above | pynput hotkey strings |

## Rebuild the database

The released `lorebook.sqlite` covers every Forever quest, NPC, item and object, plus wiki lore
for Redridge Mountains and Blackfathom Deeps. To rebuild it, or to add lore for more zones:

```
bash scripts/fetch_sources.sh        # once: clones pinned Questie + QuestieDB, runs QuestieDB's
                                     # Forever export, converts it to data/build/*.jsonl
python scripts/build_db.py                                   # Questie data + zones + seed lore
python scripts/build_db.py --scrape                          # + wiki lore (uses data/wiki-cache)
python scripts/build_db.py --scrape --cache data/wiki-cache --zones "Redridge Mountains" "Elwynn Forest" "Westfall"
```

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
- **Game terms:** the addon only reads game state and draws pixels, and the companion never sends
  input to the game. Still, broadcasting game state to an outside program through the screen is a grey
  area under Blizzard's terms. Use it at your own judgement.
- World of Warcraft is a trademark of Blizzard Entertainment. This project is not affiliated with or
  endorsed by Blizzard.
