# Decisions

A log of the decisions this project has acted on, and why. Each entry is
added by the PR that acted on it. Newest first. How and when to add one:
[`AGENTS.md`](AGENTS.md) "Recording decisions".

<!-- Entry format — copy for each new decision, numbering upward:

## D-1 — Short name of the decision

`YYYY-MM-DD` · #PR · Accepted   (or: Superseded by D-n)

**Decision:** What was chosen, in a sentence or two.

**Why:** The reason — the constraint, goal, or evidence that settled it.

**Considered:** The alternatives, and why each lost. Omit if there were none.
-->

## D-42 — Buttons under the compass and key bindings replace the macros

`2026-12-20` · PR (this change) · Accepted

**Decision:** The addon draws three small buttons under the compass (at the top centre in strip
style): Location, NPC and Inspect, with the game's own map, speech-bubble and spyglass icons and a
tooltip each. Location and NPC fire at once. Inspect can't read the world while the cursor is on the
button, so clicking it arms Inspect for 8 seconds: it fires on the first creature or object tooltip
the cursor meets, or when the cursor rests on the world for a second; a right-click or a second click
cancels. `Bindings.xml` adds key bindings for all three under Key Bindings > AddOns > WoW Lorebook;
the Inspect key reads what is under the cursor at once. `/lore buttons` hides or shows them; the slash
commands stay.

**Why:** Reif (2026-12-19): "the macro setup is annoying, and I think buttons below the compass would
be more convenient UX." Key bindings need no setup and keep Inspect a single press.

**Considered:** Inspect firing on the next world click (an addon can't see clicks on the world);
a countdown after the click (slower and blind to what the cursor lands on); buttons only, no
bindings (Inspect would always take two steps).

## D-41 — Protocol v2: what the cursor is on

`2026-12-20` · PR (this change) · Accepted

**Decision:** At an Inspect trigger the addon reads what the cursor is on: a creature under it
(mouseover; players skipped) puts its NPC ID in the NPC field and its name's hash in a new 3-byte
hover field; otherwise a world object's tooltip (`GameTooltip` owned by `UIParent`) puts its first
line's hash there. The hash is the low 24 bits of the CRC-32. The frame stays 87 bytes: version 2
carries 19 quest IDs instead of 20 and the hover hash at offset 81. The companion still decodes
version 1 frames.

**Why:** The rebuilt Inspect (D-40) needs to know what the player points at to give specific lore
("point your cursor at a plant in Stranglethorn Vale"). Herbs, chests, signs and creatures all show a
tooltip with their name, which the library can match exactly with no model call; only scenery needs
the vision model.

**Considered:** a bigger frame (more gems, a new compass layout and reader); a full 32-bit hash
(needs a fourth byte the frame doesn't have); sending the name's text (far too long); keeping 20
quest slots and dropping the cursor position (Inspect's crops need it). One quest slot is the
cheapest loss: a full log is 20 quests, and the 20th only loses its "close by" hint.

## D-40 — Lore comes from a written library; the model only answers the inspect query

`2026-12-20` · PR (this change) · Accepted

**Decision:** Location, NPC and Inspect show snippets written ahead of time, two or three sentences
each, filed against entities (places, creature families, plants, objects, people, groups, topics) in a
tree with links, tagged with facets (biology, history, legend, belief, faction, trade, ...) and an
obscurity. A deterministic resolver walks from the most specific snippets out (the entity, what names
it, what is linked to it, broader entities, things of the same kind here, the place) and takes the
first not shown lately. The local model writes no lore: when Inspect points at something the library
can't name from the game (D-41), it answers a JSON object held to a schema through llama-server's
`response_format` (one of the entities that could be here, or the kind of thing, the facets, a few
words on what it is), and the resolver does the rest. Location and NPC never call it. The library
lives in `data/lore/<zone>/`; Stranglethorn Vale is the pilot (109 entities, 163 snippets). Zones
without a library show their deepest tidbit or fact-card lines. The prompt templates, the narration
cache and pre-warm, the fallback timer, the bio in prompts and NPC chat (a typed line answered in
character) are gone; `fallback_seconds`, `prewarm` and `cache_size` leave the config and
`inspect_timeout` (10 s) joins it. Docs: `docs/lore-library.md`.

**Why:** Reif (2026-12-19) found the blurbs still generic summaries that the Vocalize addon already
covers, "not really taking advantage of what a local LLM has to offer versus a library of static
text", and performance rough; he asked whether a big database of assembled content, with the model
only bridging messy input to it through a structured schema, would lighten the model's load. On
2026-12-20: "Rebuild it. Let's make sure there's enough detail in that schema to get interesting
lore... It can't just be a generic zone,subject plus a random message from a bucket. Otherwise every
inspect in STV will give you the same shit. The flip side of this mode is we're going to have to
generate a lot of lore snippets and file them intelligently." Entity-level keys, facets, links and a
ladder of fallbacks make different things in one spot give different lore, and the seen list makes
a second look give something new. Written snippets can be checked against their sources; generated
prose couldn't.

**Considered:** keeping the model as the writer with better facts (the generic tone and the latency
stay); zone and subject buckets with a random pick (exactly what Reif ruled out); letting the model
pick snippet IDs directly (a long list per query, slower, and no better than the resolver once it
knows the entity); a free-text answer from the model (a schema-held answer can't wander or invent).

## D-39 — The signal is a compass, redrawn on events

`2026-12-18` · direct to main · Accepted (prototype; Reif to choose)

**Decision:** The addon draws the signal as a small compass at the top centre of the screen by
default: the 7-cell plaque along the top of a round bezel, the 116 data cells as two rings of gems
(cell 2: 84 x 90 px), our own face and a needle that turns with `GetPlayerFacing()`. `/lore move`
drags it, `/lore reset` puts it back, and `/lore style strip` brings back the corner strip, which
stays until Reif chooses. The signal is redrawn on triggers, subzone changes, entering the world,
display changes and slash commands, plus a 30-second heartbeat, instead of twice a second;
`/lore live` restores the old rate. Gem positions are integer pixels generated by
`scripts/gen_layout.py` into `Layout.lua`; the art is drawn by `scripts/make_compass_art.py` (TGA, our
own shapes and the OFL Cinzel font; no Blizzard art). The reader searches the whole monitor after
its first look in the configured corner, then reads a small box around the signal and searches again
when it's lost, so the compass can sit anywhere.

**Why:** Reif (2026-12-18) found the strip hacky and asked for something graphical that serves the
same purpose, adding that the data only needs reading around `/lore`, so slower is fine, while
automatic Location, pre-warm and Inspect keep working ("the interval is relatively coarse; the local
LLM call has latency anyway"). Gems that change only on events don't flicker. Triggers, subzone
changes and the cursor are drawn the moment they happen, so those features lose nothing; only the
nearby-quest labels between triggers can be up to 30 s old.

**Considered:** A thin compass bar at the top centre (option B in
`docs/mockups/signal-options.png`; less like a game element, so kept as a mockup); hiding the data and
flashing it only on events (option C; the companion skips the first frame it sees, so one started
late would miss a command, and a flash is easy to miss at 10 Hz); a compass with fewer bytes
(would need a new frame layout and break the wizard's and companion's reader for no gain); floating
positions computed in Lua (rounding could differ from Python's by a pixel).

## D-38 — The signal calibrates itself: four levels per channel

`2026-12-18` · direct to main · Accepted

**Decision:** Each cell's R, G and B each carry one 2-bit symbol as one of four levels (0, 85, 170,
255), and the signal starts with a plaque: three primaries that mark the layout, then four greys at
those levels. The reader reads the greys as they appear on screen and decodes with thresholds halfway
between them, so any colour curve that keeps the levels in order and at least 16 apart decodes with
no setting to change. The 87-byte frame is unchanged (version nibble 1); it now takes 123 cells
instead of 29. The game's Gamma, Brightness and Contrast are only shown in `/lore status`, and the
diagnostics' strip check now reports the greys and margin as read, or whether the signal is missing
or failing its checksum, instead of comparing the header colour.

**Why:** Reif's PC turned the drawn colours into others ((170,85,255) read as (186,110,253),
(178,5,157) as (179,16,175), (0,0,80) as (6,6,84)) until Gamma, Brightness and Contrast were reset, and
he asked for something that doesn't depend on one video setting, preferably with nothing to set by
hand. Those readings are not one curve per channel (blue 255 read lower, low values rose by up to 11),
so undoing them from the CVars wouldn't be reliable; measuring on screen covers whatever the settings,
driver or monitor do. Those readings decode in the tests even with up to 12 of extra noise on every
channel.

**Considered:** Reading the CVars in the addon and pre-distorting colours (the game doesn't document
the curve, and drivers and HDR change it again); a config setting for the tolerance (manual, and
8-bit colour can't absorb shifts of 11-16 per channel); two levels per channel (more robust but 246
cells); eight levels (fewer cells, but gaps of 36 leave too little room for shifts like Reif's).

## D-37 — A launcher with guided setup and diagnostics

`2026-12-18` · direct to main · Accepted

**Decision:** The companion gets a double-clickable `Lorebook.bat` that makes the venv, then runs
`python -m lorebook.wizard`: a console setup that finds the database, `llama-server`, the model and
its projector, the monitor and the corner and writes them to `config.toml` (a new `[server]`
section), and a menu to start, check, test the strip, demo, show settings, zip a debug report and
stop a leftover server. `llama-server` runs in the background with its output in a log, and its
failures are explained from that log. Diagnostics live in `lorebook.doctor` and the strip probe
reads through the companion's own reader. A missing monitor is now a message, not a crash.

**Why:** Reif's first in-game test (2026-12-17) took many manual steps: cd'ing, activating the venv,
finding the config, running `llama-server` in another window, looking up commands, a `--monitor 2`
IndexError on one monitor, and a strip that failed because in-game Gamma, Brightness and Contrast
lightened it, found only with a one-off probe script. He asked for one convenient, repeatable process
and more debug tools.

**Considered:** A Qt setup window (nicer, but more code and harder to test; the console also shows
the companion's and the server's output in one place, and Qt is still used for the Browse dialog); a
PowerShell script (Windows-only logic that the tests can't run); searching whole drives for models
(slow, and it would look through folders the user didn't name). The strip's colour tolerance and a
graphical replacement are another thread's work, so the diagnostics call the reader's public
functions rather than its internals.

## D-36 — Coverage wave 6: battlegrounds and Forever-only zones

`2026-12-17` · #14 · Accepted

**Decision:** The coverage list gains wave 6: Warsong Gulch, Arathi Basin and
Alterac Valley, and the Forever-only zones Riverglades, Shen'dralas, Mount
Hyjal and Zephras Isle (7 places, one fixture each). In zones that exist only
in Forever, the Forever content a page describes counts as in-world, including
NPC IDs above 200000; Season of Discovery content and anything from The
Burning Crusade onward stay out. Mount Hyjal's zone card takes its Classic-era
history from the general article and its Forever state from the wiki's
"Mount Hyjal (Forever)" page, cited second. Battleground cards describe the
place and the conflict, not the game rules. Alterac Valley's battleground
gets its own card from the page already carded as an Alterac Mountains
subzone (as in D-33). Species pages stay skipped.

**Why:** Reif's go-ahead (2026-12-17) to finish the coverage with the
battlegrounds and Forever-only zones. The player's client is Forever, so its
own zones are part of the world the narrator describes.

**Considered:** Treating Forever-only content like Season of Discovery and
skipping it; that would leave these zones with nothing to say. A per-zone page
override in the coverage list for Mount Hyjal; left out because one second
source on the card does the job.
## D-35 — Recall opens a parchment journal

`2026-12-17` · direct to main · Accepted

**Decision:** The recall key and tray item open the journal from
[`docs/ui-design.md`](docs/ui-design.md) "Journal (recall)" instead of
replaying old narrations one at a time in the narration panel. It is a
parchment spread in a dark cover, centred on screen: the last `history_size`
narrations on the left with their kind and age, the chosen one on the right
with the facts it drew on and its wiki links, Older / Newer below. It takes
clicks; Esc, the close button or the recall key close it. The facts list
leaves out the prompt's notes on the player's quests. The narration panel
keeps the page names in its credit line for now.

**Why:** Reif said yes to building it. Paging old text over the world was
hard to read and hid the sources; a book is how the game shows text you read.

**Considered:** Keeping the step-back recall as an option (two ways to do one
thing); moving the page names off the panel now (the journal is one key away,
but the credit line costs nothing and keeps the attribution in view).

## D-34 — Coverage wave 5: levels 50 to 60 and the raids

`2026-12-17` · #13 · Accepted

**Decision:** The coverage list gains wave 5 of the plan in
[`docs/coverage.md`](docs/coverage.md): the twelve level 50 to 60 zones with
Blackrock Spire, Dire Maul, Scholomance, Stratholme, Blackwing Lair, Ahn'Qiraj
and Naxxramas (19 places, one fixture each), under the same Classic-era-only
rule as D-31. A page that two zones share across a border (Blackrock Mountain,
the Altar of Storms, Darrowmere Lake, the Thondroril River) gets one card
worded for both sides, because a card applies to every entity from its source
page. Derivative tidbits that read as guesses about motives or causes, or that
repeat a distinctive number from game text, are cut.

**Why:** Reif's ask (2026-12-16) to keep pushing toward full world coverage,
taken in plan order, and his go-ahead (2026-12-17) to finish this round after
the usage stop.

**Considered:** Two zone-specific cards for each border page; the build keeps
only the last one for every entity of that page, so one side would read wrong.

## D-33 — Coverage wave 4: levels 30 to 50, Zul'Farrak deferred

`2026-12-17` · #12 · Accepted

**Decision:** The coverage list gains wave 4 of the plan in
[`docs/coverage.md`](docs/coverage.md): the nine level 30 to 50 zones with
Razorfen Downs, Uldaman, Maraudon and the Sunken Temple (13 places, one
fixture each), under the same Classic-era-only rule as D-31. Zul'Farrak is
left out of the list until Questie maps its instance; its outdoor subzone in
Tanaris gets a card. A dungeon whose page is already carded as a subzone of an
outdoor zone (Razorfen Downs, Uldaman) also gets a dungeon card from the same
page, so the instance resolves too. Facts that read as quest steps or item
drops, and claims a page could not place in the Classic era, are left out.

**Why:** Reif's ask (2026-12-16) to keep pushing toward full world coverage,
taken in plan order. Zul'Farrak can't resolve without Questie's instance map,
and a card for it would never be picked.

**Considered:** Mapping Zul'Farrak by hand in `extra_subzones`; left for a
change that also checks the instance id in game.

## D-32 — Dark narration panel, bottom centre

`2026-12-17` · direct to main · Accepted

**Decision:** The narration panel is drawn in the dark style from
[`docs/ui-design.md`](docs/ui-design.md): a near-black see-through panel with
a thin bronze edge, a round mode icon (compass, speech mark, eye), a gold
title with the zone in grey beside it, cream body text, and a grey credit
line with the recall key. It sits at bottom centre above the action bars,
520 px wide. Titles and body use Cinzel and Alegreya, bundled under the SIL
Open Font License; `font_title` and `font_body` take another font file or
installed family. The old parchment look stays as `overlay_style =
"parchment"`. Streamed text is redrawn at most every 50 ms. The parchment
recall journal and protocol v2 wait.

**Why:** Reif chose the dark panel from the mockups ("The dark panel rocks.
Let's use that"). Pop-up text in the game is dark and see-through (tooltips,
the talking head); bottom centre is where the talking head sits and is free
in Classic. Open fonts keep Blizzard's fonts out of the repo (D-29).

**Considered:** Parchment as the default (reads as a quest log, not a voice);
keeping the corner spot (far from where the eye is); the game's own fonts
(not ours to ship).

## D-31 — Coverage waves 2 and 3: Classic-era state only

`2026-12-16` · #11 · Accepted

**Decision:** The coverage list gains waves 2 and 3 of the plan in
[`docs/coverage.md`](docs/coverage.md): the remaining starting zones and
capitals, and the level 10 to 30 zones with their four dungeons (18 places).
Cards and tidbits keep only the Classic-era state: where a wiki page now
describes a Cataclysm rework, a flood or a Season of Discovery addition, only
its earlier material is used, and SoD-only pages go in `skip_sources`. A wiki
page shared by subzones of two zones (a pass or tunnel between them) gets one
card worded for both, since a card applies to every entity from its source
page. Ironforge's and Darnassus's districts are added as `extra_subzones`,
named as their wiki pages name them.

**Why:** Reif asked to keep pushing toward full game-world coverage; the
waves follow the order already planned. The addon narrates Classic, so
later-expansion lore would describe a world players can't see.

**Considered:** Writing only the zones and leaving dungeons for later: the
four dungeons sit in these levels and were cached in the same scrape.

## D-30 — Derivative lore, marked and cited

`2026-12-16` · #11 · Accepted

**Decision:** Lore we extrapolate in our own words is allowed, as tidbits of
`source_kind` `derivative`. A derivative tidbit joins facts from its cited
wiki pages or draws out what they imply (a connection between two places, a
consequence of a stated fact, what a traveller would notice there), but never
adds an event, person, date or relationship the sources don't state. Each
one names its basis in `source_url` and `source_ref`, so it can be checked;
the build refuses one that doesn't. It is public (the wiki is CC BY-SA and
the words are ours) and is told apart from stated facts by its kind. Fact
cards stay what a page states, distilled.

**Why:** Reif, in chat: "Writing derivative content is OK. Don't make up
events that didn't happen, but extrapolation is good." Tidbits are already
the channel for deep cuts, one at a time, with a source each; keeping cards
to stated facts leaves the narration's base checkable.

**Considered:** A `derived` list on fact cards: it would mix extrapolation
into every narration and need a schema and prompt change; left for later if
narration needs it.

## D-29 — No game text on the public side

`2026-12-16` · #9 · Accepted

**Decision:** D-27's local-only rule covers all of Blizzard's game text,
not only quoted tidbits. The 24 hand-written tidbits drawn from game text
move from `data/seed/tidbits.json` to `data/local/tidbits.json`, which git
ignores. Public builds leave out quest log text (`quests.text`), the game's
objective labels (replaced by generated ones such as "Slay {NPC}"), NPC
speech (`quotes_json`) and wiki sections that copy game text (Quotes,
Gossip, On-click, Adventure Guide). Local builds put quest text, objective
labels and up to three gossip lines per NPC back from the pinned dump. The
public check counts each of these and fails on any. One fact card that
quoted an epitaph now describes it. Names and titles of NPCs, quests, items
and places stay: they identify things, and the overlay can't work without
them. Git history is left as it is for now.

**Why:** Reif, asked whether the rule covers the hand-written tidbits and
the quest text already in the public database: "Yes, I think so. It's
annoying but I don't want to publish an addon that violates tos".

**Considered:** Keeping the hand-written tidbits in git because they are
paraphrases: they follow the game's wording closely, so they go with the
rest. Dropping names too: the resolver, Questie and the wiki all key on
them. Rewriting history to purge old commits: it can't be undone, so it
waits for Reif's word (open question in `SPEC.md`).

## D-28 — How tidbits are built and picked

`2026-12-16` · #8 · Accepted

**Decision:** Local builds quote game text automatically from the
cmangos/classic-db dump pinned at commit `9f8848e` (checked by SHA-256):
quest completion text for the NPC who ends the quest (obscurity 2, 3 per
NPC), gossip for its NPC (obscurity 1, 2 per NPC), and sentences naming a
zone or subzone in books, item texts and other zones' quests (obscurity 3, 4
per place). Sentences must carry a name, no `$` code or number, and no
instruction or shop and reward talk. Quotes keep the game's words and say who
says them or where they are written. Public builds take one tidbit from every
scraped wiki page with an "In the RPG" section (era `rpg`, obscurity 3).
`scripts/local_tidbits.py` turns a public database (the release) into a
local one, so players need nothing but the repo and Python. Narration adds at
most one tidbit, picked by obscurity, then least recently seen, then the most
specific entity, then ID; open quests' text and the last `tidbit_memory` (20)
tidbits shown are skipped, and a tidbit counts as seen only when its
narration is shown.

**Why:** The deep-cut task found game text the best source, and hand-writing
tidbits for every zone would take long; automatic quotes give about 3,000
tidbits across the covered world in seconds, and quoting rather than
paraphrasing keeps the model from adding to them. Marking a tidbit seen only
when shown keeps prewarm and the prompt cache in step with what is asked.

**Considered:** Hand-written tidbits only (too slow for full coverage, kept
as a seed for the best ones); wiki Notes and Trivia sections (mostly
out-of-character or later-era facts); marking a tidbit seen when its prompt
is built (a prewarm would use it up before the player asks).

## D-27 — Game-text tidbits stay in local builds

`2026-12-16` · #8 · Accepted

**Decision:** Tidbits taken from Blizzard's game text (quest text, books,
NPC speech, item text) are made only in local builds, on each player's own
machine. The public database and the GitHub release leave them out, and
the build and `--verify` prove it. Wiki tidbits (CC BY-SA, credited) go in
the public build. Rewriting game-text tidbits in our own words for the public
build is left for later. Reif's words: "Local builds. We can approach the
rewrite later."

**Why:** The game text is Blizzard's; cmangos ships it under a fair-use,
non-commercial claim, which a published database shouldn't lean on.

**Considered:** Shipping game-text tidbits in the release (answered no);
rewriting them in our own words now (deferred).

## D-26 — Fact cards for the test set

`2026-12-16` · #6 · Accepted

**Decision:** The test set's zone, subzone and NPC pages get cards under the
same rules as D-15, written zone by zone from one rule sheet and merged into
`data/seed/fact_cards.json`. Pages about Season of Discovery, later patches,
planned places that were never built, disambiguation and generic creature
types go to `skip_sources`. Same-named places that share one wiki page (The
Great Sea, the Southfury River) get one card, which applies to all of them.
A place card with only a one-line page gets one fact from that line, or none
and a skip when the place doesn't exist.

**Why:** The coverage task needs cards for the new zones so the picker has
sourced facts there, and the database build now belongs to that task.

**Considered:** Cards for places only, leaving NPCs to query-time cards
(NPCs with real wiki lore read much better with a card); keeping Season of
Discovery pages, since Forever includes some of that content (left as an
open question in `SPEC.md`).

## D-25 — Gemma 4 E4B is the default model

`2026-12-16` · #5 · Accepted

**Decision:** The default narrator is Gemma 4 E4B (Q4_0) with
`--reasoning off`, one server on port 8080 for text and vision.
LFM3-Omni-2B is the light option.

**Why:** On the developer's RTX 3070 Laptop it was as fast as the 2B on
location and Inspect, used only about 0.3 GB more, kept closer to the facts
and wrote better NPC lines. The developer chose it.

**Considered:** LFM3-Omni-2B (twice the tokens per second, but the extra
speed only shows on NPC replies, already under a second on both).

## D-24 — Benchmark warm prompts too

`2026-12-16` · #5 · Accepted

**Decision:** `lorebook.bench --warm` adds runs with llama-server's prompt
cache on, after one priming request, beside the cold runs. Inspect has no warm
row, since every screenshot is new.

**Why:** The first PC test measured cold prompts only, so the caching
benefit was untested.

## D-23 — Prompt-owned reply budget; thinking off

`2026-12-16` · #5 · Accepted

**Decision:** Each prompt carries its reply budget (100 tokens) and the
endpoint's `max_tokens` is only a ceiling. The template states a word limit
(under 60 words; Inspect under 45). Requests send
`chat_template_kwargs: {enable_thinking: false}`, and a stream that starts
with `reasoning_content` stops at once with an error, so the facts show.

**Why:** On the PC test, an older `config.toml` with `max_tokens = 400` let
the 2B write 154 words, and Gemma 4's thinking used up the budget, leaving
blank or 5-second-late replies.

**Considered:** Letting a thinking model think within a larger budget (too
slow for narration); migrating old config files (the budget belongs to the
template, not the endpoint).

## D-23 — Deep-cut tidbits from game text, in their own table

`2026-12-16` · #PR · Accepted

**Decision:** Narration adds at most one "tidbit" per line: a short, sourced fact the player is
unlikely to have read, kept in a new `tidbits` table beside `fact_cards`. The main source is the
Classic game text in the cmangos/classic-db dump (books, quest and completion text, NPC speech);
the second is the wiki's Notes, Trivia, History and "In the RPG" sections, already in the cache.
Each tidbit carries an era tag, and `later` ones are skipped. Plan and schema:
[`docs/tidbits.md`](docs/tidbits.md).

**Why:** The developer wants the addon to tell players things they don't know about where they
are, not repeat what's on screen. Game text is canon for the era, exact, keyed by ID, and needs
no new scraping; most of it is text players skip or never see.

**Considered:** Wowhead, the old Wowpedia and WoWWiki archive, and the Wayback Machine: blocked
here and adding little over the game data and the wiki. Putting tidbits into `fact_cards.facts`:
mixes "what this place is" with "what you didn't know", and loses per-tidbit source and era.

## D-22 — Synthetic subzone IDs include the parent

`2026-12-16` · #3 · Accepted

**Decision:** A synthetic subzone's area ID is a negative CRC-32 of its
parent's area ID and its name, not of its name alone.

**Why:** Stormwind City and Undercity both have a district called The Canals;
with the old ID, the second row replaced the first.

## D-21 — Resolution fixtures on a committed slice of Questie data

`2026-12-16` · #3 · Accepted

**Decision:** Game-state fixtures for every coverage zone live in
`companion/tests/fixtures/game_states.json`. The tests build a database from
a small committed slice of the real zone and NPC data (about 25 KB, cut by
`scripts/make_fixture_slice.py`), and `scripts/coverage.py` runs the same
fixtures against the full built database. A test fails if a coverage zone has
no fixture.

**Why:** The developer asked for a broader range of test fixtures to work
toward full coverage. `data/build/` is not in git (D-11), so `check` needs a
slice to test against real IDs and name clashes. The slice is GPL-3.0 like the
data it comes from (D-5).

**Considered:** Hand-made zone rows like `conftest.py` (would not catch
clashes in the real data); tests against the built database (absent in CI, so
they would skip).

## D-20 — A coverage list drives the scraper; a representative test set

`2026-12-16` · #3 · Accepted

**Decision:** `data/seed/coverage.json` lists the zones to scrape in sets, the
NPC page limit and subzones Questie lacks; `build_db.py --scrape` reads it by
default. The `test` set adds 16 places: four starting zones (Elwynn Forest,
Teldrassil, Durotar, Tirisfal Glades), three capitals (Stormwind City,
Orgrimmar, Undercity), Westfall (an outdoor dungeon entrance), The Barrens and
Stranglethorn Vale (the zones with the most subzones, with neutral ports),
five dungeons (The Deadmines, Wailing Caverns, Ragefire Chasm, Scarlet
Monastery, Blackrock Depths) and the Molten Core raid. City districts missing
from Questie are listed as extra subzones from each city's wiki page.

**Why:** The developer wants to work toward the whole game world and asked for
broader fixtures. The set stresses both factions, both continents, cities
with no subzone data, zones with many subzones, dungeons with several maps or
wings, a dungeon inside a city, and a raid. A list keeps adding zones to a data
change.

**Considered:** Scraping the whole world now (about 15,000 pages at the
polite rate, and fact cards can't keep up); passing zones on the command line
only (no record of what's covered).

## D-19 — Fix faction names in NPC lines

`2026-12-16` · #2 · Accepted

**Decision:** NPC identity lines map the database's faction values
("Alliance", "Horde", "Alliance and Horde", "Hostile") to words.

**Why:** The old map used the letters A and H, which never matched, so no
NPC line said whose side they were on.

## D-18 — Benchmark script for model choice

`2026-12-16` · #2 · Accepted

**Decision:** `python -m lorebook.bench` times first token, total time and
tokens per second per mode against a running `llama-server`, using the demo
prompts, with prompt caching off. The README lists rough VRAM for the 2B and
4B options and recommends `-c 2048 --parallel 1`.

**Why:** The developer weighs a 2B against a 4B model on an 8 GB laptop GPU
shared with the game; only numbers from that PC can settle it.

**Considered:** Picking a model now from published figures, rejected because
speed with the game running is the question.

## D-17 — Short, cached, pre-warmed narration with a facts fallback

`2026-12-16` · #2 · Accepted

**Decision:** Every prompt asks for 2 or 3 short sentences, `max_tokens`
defaults to 100 and replies are trimmed to the last whole sentence. Text
narrations are cached in memory by prompt (`cache_size` 64). A new subzone is
narrated in the background when idle, and a request for it adopts the running
narration. If nothing has streamed after `fallback_seconds` (6), the facts
show as bullets; if the model fails they stay up.

**Why:** The developer found the first narration far too long and slow and
asked for short paragraphs, with performance as the key constraint.

**Considered:** A disk cache (not needed yet; prompts change with bio and
quests). Pre-warming NPC chat (needs the player's line).

## D-16 — Deterministic fact picker and prompt template

`2026-12-16` · #2 · Accepted

**Decision:** The context builder picks at most 8 facts in a fixed order
(subzone identity and facts, nearby quest lines, zone identity and facts,
hook) and fills a fixed template; the model only writes prose. Wiki text no
longer goes in the prompt. Places and NPCs without an authored card get one
at query time from their first lore sentences and Questie record.

**Why:** The developer asked for deterministic retrieval of structured lore
with a template, instead of an open question and raw wiki text, so a small
model has less to read and less room to wander.

**Considered:** Asking the model to summarise wiki text at run time (slow on
a 2B model, and not repeatable).

## D-15 — Hand-written fact cards, built into the database

`2026-12-16` · #2 · Accepted

**Decision:** Fact cards are written by the agent from the cached wiki pages
into `data/seed/fact_cards.json` (attributed CC BY-SA derivative) and loaded
into a `fact_cards` table by `build_db.py`. A card keys to its NPC IDs, else
to every entity whose lore came from its first source page, else to its name.
Cards hold 1–6 facts, all from their sources, Classic era only. The file's
`skip_sources` drops wiki pages that matched the wrong entity.

**Why:** The developer asked for cards to be written in Duet sessions, not
generated on their PC, and for no invented lore. Two scraped pages described
a different thing with the same name.

**Considered:** Generating cards with the local model at build time (uses
the developer's PC and can invent facts); padding thin entities to 3 facts
(would mean inventing).

## D-14 — Commit straight to `main`

`2026-12-16` · direct commit · Accepted

**Decision:** Changes commit directly to `main` after a local green `check`.
PRs are optional, and the agent merges its own. The PR template is removed.

**Why:** The developer asked to keep the process lite for a one-developer,
one-agent repo; a PR per change added steps with no reviewer to read them.

**Considered:** Squash-merged PRs with a required CI check (D-13), dropped as
too heavy for now.

## D-13 — Adopt the lite repo template

`2026-12-16` · #1 · Partly superseded by D-14

**Decision:** The repo follows the lite template (`AGENTS.md`, `SPEC.md`,
`DECISIONS.md`, one `check` gate in CI, squash-merged PRs). The template's own
build decisions were cleared from this log. `docs/PLAN.md` was folded into
`SPEC.md`, and the protocol moved to `docs/spec/protocol.md`.

**Why:** One home per fact: the spec holds the design, this log holds the
reasons, and the README holds setup and use.

## D-12 — `check` runs the Lua addon tests and the companion's pytest suite

`2026-12-16` · #1 · Accepted

**Decision:** `scripts/check.sh` runs `addon/tests/test_addon.lua` under Lua
5.1, then `pytest` in `companion/` headless (`QT_QPA_PLATFORM=offscreen`). It
fails if no Lua interpreter is found, so the Lua → pixels → Python round-trip
test never silently skips. CI installs Lua 5.1 and the system libraries Qt
needs, then runs `check`.

**Why:** Both halves of the protocol must be tested together, and local and CI
should run the same command.

**Considered:** Adding a linter and type checker now. Deferred: the stack has
none configured, and adding one would mean a large reformatting change.

## D-11 — Generated data stays out of git; the database ships as a release asset

`2026-12-16` · #1 · Accepted

**Decision:** Git holds the scripts and the small hand-written seed
(`data/seed/`). `data/build/` (about 14 MB of JSONL), `data/wiki-cache/`
(scraped HTML) and `data/lorebook.sqlite` (about 9 MB) are ignored. The built
database is attached to a GitHub release, and the README says how to rebuild
it.

**Why:** The build outputs are large, binary or regenerated wholesale, so they
bloat history. Scraped wiki HTML shouldn't be redistributed as-is. A release
asset still saves players a rebuild that needs bash, git, Lua and a slow,
polite scrape.

**Considered:** Committing the database (history grows with every rebuild);
Git LFS (extra setup for one file).

## D-10 — Synthetic subzones for dungeon rooms Questie lacks

`2026-12-16` · #1 · Accepted

**Decision:** Dungeon rooms missing from Questie's zone data (for example
Moonshrine Ruins in Blackfathom Deeps) are added as synthetic subzones.

**Why:** The strip carries a hash of the subzone name; without a matching row,
Location in those rooms would fall back to the whole instance.

## D-9 — Secret values become 0 plus a flag

`2026-12-16` · #1 · Accepted

**Decision:** Before reading a unit value, the addon checks `issecretvalue` /
`canaccessvalue`. A secret target sends NPC ID 0 and the `target hidden` flag,
and NPC mode says it can't make out who that is.

**Why:** Forever hides some unit identities (for example in combat); touching a
secret value errors, and guessing would be wrong.

## D-8 — Automatic Location is throttled per subzone change

`2026-12-16` · #1 · Accepted

**Decision:** Entering a new subzone fires Location at most once every 90
seconds (`auto_location_cooldown`); an explicit request in the same subzone
always runs. `/lore auto` toggles it.

**Why:** Riding through several subzones shouldn't queue a narration for each.

## D-7 — Local llama.cpp through its OpenAI-compatible API

`2026-12-16` · #1 · Accepted

**Decision:** The companion talks to `llama-server` over the OpenAI-compatible
chat API with streaming, one endpoint for text (port 8080) and one for vision
(8081). One VLM can serve both.

**Why:** Runs on the player's own GPU with no account or cost, and the same API
works with other local servers.

## D-6 — Wiki lore from article pages, not the MediaWiki API

`2026-12-16` · #1 · Accepted

**Decision:** The scraper reads `warcraft.wiki.gg/wiki/<Title>` article pages,
waits 1.5 s between requests, caches every page, and keeps each entry's URL.
Its robots.txt parser merges every `*` group. Sections about later expansions
are dropped, and seed lore is removed wherever a wiki page exists.

**Why:** The wiki's robots.txt disallows `/api.php` for all agents but allows
article pages (Python's stdlib parser reads only the first `*` group, so it
missed rules). Its Content-Signal says `ai-train=no, use=reference`; the
project only looks lore up at play time. Forever's world is Classic-era.

**Considered:** The MediaWiki API (cleaner, but disallowed); kept behind
`--wiki-mode api` for wikis that allow it.

## D-5 — Quest and NPC data from QuestieDB's Forever export

`2026-12-16` · #1 · Accepted

**Decision:** Quests, NPCs, items, objects and zones come from QuestieDB's
`tools/export-forever.lua --include-authored`, at revisions pinned in
`scripts/fetch_sources.sh`.

**Why:** It is the maintained source of Forever data, including Forever's
changed map frames (Redridge is one of the zones whose frame moved). Pinning
makes builds reproducible. The data is GPL-3.0, so derived files are treated
as GPL-3.0 when shared.

## D-4 — Subzones matched by a CRC of their English name (English clients only)

`2026-12-16` · #1 · Accepted

**Decision:** The strip carries CRC-32 of `GetSubZoneText()`, and the database
stores CRC-32 of English subzone names. v1 supports English clients only.

**Why:** Classic-era clients expose no stable subzone ID to addons, and four
bytes fit any name. Localized names can be added to the database later without
changing the protocol.

## D-3 — An 87-byte frame with 3-byte quest IDs, a version and a CRC-16

`2026-12-16` · #1 · Accepted

**Decision:** The frame is 87 bytes (29 cells): 20 quest slots of 3 bytes each,
a version nibble with flags, and CRC-16/CCITT-FALSE over the rest.

**Why:** Forever quest IDs go above 65,535 (for example 97279), so 2-byte slots
don't fit. The version byte lets the format change later, and the checksum
makes the reader reject torn or colour-shifted frames instead of misreading
them.

**Considered:** The original brief's 64-byte frame with 2-byte quest IDs and
no checksum.

## D-2 — Addon-to-companion channel is a pixel strip

`2026-12-16` · #1 · Accepted

**Decision:** The addon draws its state as solid colour cells in a screen
corner (configurable corner and cell size 1-4 px), and the companion reads them
from a screen capture.

**Why:** WoW addons can't write files at runtime or open sockets; reading
pixels needs no game memory access or injected code.

## D-1 — Target WoW Forever, also load on Classic Era

`2026-12-16` · #1 · Accepted

**Decision:** The addon targets WoW Forever (interface 16001) and also loads on
Classic Era (11508), feature-detecting each API.

**Why:** Forever is the client Reif plays. Its content is Classic-era, but it
exposes modern API namespaces (`C_QuestLog`, `C_Map`, secret values), so
feature detection keeps one addon for both.
