# Tidbits

Deep-cut lore: short, sourced facts that tell players what the screen doesn't. Fact cards
([SPEC.md](../SPEC.md) "Data") describe a place; tidbits add what most players never read. This
page covers where tidbits come from, the public and local builds, and how narration uses them.
Choices behind it: [`DECISIONS.md`](../DECISIONS.md) D-23, D-27, D-28 and D-30.

## Sources

| Source | What it gives | Quality | Terms | Access |
|---|---|---|---|---|
| Game text in the [cmangos/classic-db](https://github.com/cmangos/classic-db) dump (patch 1.12) | In-game books, plaques and letters (`page_text`), full quest text including completion text (`quest_template`), NPC speech and gossip (`broadcast_text`, `npc_text`), item flavour text | Canon for the Classic era, exact wording, joins to zones and NPCs by ID | Database GPL-3.0; the text itself is Blizzard's, which cmangos ships under a fair-use, non-commercial claim | One 13 MB file from raw.githubusercontent.com, already reachable |
| warcraft.wiki.gg "Notes", "Trivia" and "History" sections | Odd facts, cut content, links between characters, later fates | Mixed: often cites later expansions or novels, so needs an era check | CC BY-SA 3.0; robots.txt asks for reference use only, no AI training | Already in `data/wiki-cache`; the scraper drops these sections today |
| warcraft.wiki.gg "In the RPG" sections | Town life, festivals, population, rumours from the 2003–2005 Warcraft RPG books | Not canon, but written in the Classic era and full of flavour | CC BY-SA 3.0 | Already in the cache |

Game text is the best source. Most players skip quest text, never see completion text for quests
they don't take, and never meet the other faction's quests or books in distant cities that mention
this place. Reading it costs no scraping at all.

Other sites I looked at: Wowhead (comments, NPC quotes), the old Wowpedia and WoWWiki archive, and
the Wayback Machine are blocked from these sessions. They would add little over the game text and
the wiki: Wowhead's quotes come from the same game data, and the WoWWiki archive is an older copy
of much the same pages. No new site needs to be allowed.

## What makes a tidbit

A tidbit is one or two sentences, either in our own words or quoted from the game (`quote` = 1,
with `context` saying who says it or where it is written), that:

- **adds** to what the player can see: it doesn't restate the zone, the fact card, or the text of
  a quest the player has open;
- **is sourced**: one source, cited by URL and by row (quest ID, page ID, speech ID or wiki
  section), with its licence;
- **fits the era**: tagged `classic` (in the 1.12 game or earlier), `rpg` (the old RPG books) or
  `later` (Burning Crusade onwards, novels, guides). Narration uses `classic` and `rpg`; `later`
  is kept only so the build can skip it on purpose;
- **attaches to one thing**: a zone, subzone, NPC, object or item, by the same keys as fact cards;
- **is rated for obscurity**: 1 most players in the zone will read it, 2 easy to miss, 3 a deep
  cut (another zone, the other faction, a book, an NPC few talk to).

Out-of-character facts (developer jokes, cut content, map shapes) are not tidbits: they break
immersion.

### Derivative tidbits

A `derivative` tidbit is our own extrapolation from the wiki (D-30): it joins facts from its
cited pages, or draws out what they imply, such as a link between two places, a consequence of a
stated fact, or what a traveller would notice there. It never adds an event, person, date or
relationship the sources don't state. `source_url` is its main page and `source_ref` names every
page and section it builds on; the build refuses a derivative tidbit without both. It is public,
licensed CC BY-SA 3.0 like the pages it adapts, and its kind tells it apart from what a page
states. Era is `classic`, or `rpg` when it builds on the RPG books.

## Public and local builds

Tidbits taken from Blizzard's game text stay on each player's own machine (D-27), and so does
every other piece of game text the build would otherwise load (D-29):

| Build | Made by | Tidbits | Other text | Share it? |
|---|---|---|---|---|
| **public** | `scripts/build_db.py`; the GitHub release | From the wiki only: every "In the RPG" section of a page the build scraped (`wiki_rpg`, era `rpg`), and the hand-written wiki tidbits in [`data/seed/tidbits.json`](../data/seed/tidbits.json) | No quest log text, generated objective labels ("Slay Blackrock Outrunner"), no NPC speech, wiki pages without their Quotes, Gossip, On-click and Adventure Guide sections | Yes |
| **local** | `scripts/local_tidbits.py` on a public database, or `scripts/build_db.py --local` | The public ones, plus game text: the hand-written tidbits drawn from it (`data/local/tidbits.json`, if you have it), and quotations picked automatically from the dump | Quest log text, the game's objective labels and up to three gossip lines per NPC, all from the dump | No: keep it on your machine |

A tidbit counts as game text when its `source_kind` is `quest_text`, `book`, `npc_line` or
`item_text`, its licence names Blizzard, or it is a quote. A public build fails if any such row got
in, or any quest text, game objective label, NPC speech or copied wiki section did; the database
records its mode in `meta` (`build` = `public` or `local`). To check a database before publishing
it:

```sh
cd companion && python -m lorebook.ingest.tidbits --verify ../data/lorebook.sqlite --public
```

It prints the build, the tidbit counts and what game text it found (quest text, objective labels,
NPC quotes, lore sections), and exits non-zero for a local build, or for a database marked public
that holds game text. Names and titles of NPCs, quests, items and places stay in both builds: they
identify things rather than quote them (D-29).

Rewriting game-text tidbits in our own words for the public build is left for later (D-27).

### Making a local build

From the repo root, with the public `data/lorebook.sqlite` in place (the release asset, or your
own `scripts/build_db.py` run):

```sh
python scripts/local_tidbits.py                          # changes data/lorebook.sqlite in place
python scripts/local_tidbits.py --out data/lorebook-local.sqlite   # or writes a copy
```

The first run downloads the pinned cmangos/classic-db dump (13 MB, commit `9f8848e`) into
`.sources/classic-db/` and checks its SHA-256; later runs reuse it. It needs no Lua, Questie export
or wiki cache, and takes about ten seconds. The hand-written game-text tidbits are read from
`data/local/tidbits.json`, which is not in git; without it the rest still goes in. Point the companion at the result with `db_path` in its
config if you wrote a copy.

### Quotes picked from the game text

[`lorebook/ingest/gametext.py`](../companion/lorebook/ingest/gametext.py) reads the dump and
picks, for entities in the lore database:

| From | Attached to | Obscurity | Kept |
|---|---|---|---|
| Quest completion text (seen only by players who finish the quest) | The NPC who ends the quest | 2 | 3 per NPC |
| Gossip (seen only by players who talk to the NPC) | That NPC | 1 | 2 per NPC |
| A sentence naming a zone or subzone in a book, letter or item text, or in a quest from another zone | That place | 3 | 4 per place |

A sentence qualifies when it is 40 to 240 characters, ends a sentence, carries no `$` code or
number, names something (a proper noun after its first word), and isn't an instruction ("Bring…",
"Speak to…") or shop and reward talk. The best-scoring sentences win: more names, a length near
130 characters. Quests in the same zone as a place are skipped for it, since players there read
them anyway. The same dump and database always give the same quotes.

## Storage

The `tidbits` table, next to `fact_cards` (schema in
[`lorebook/ingest/tidbits.py`](../companion/lorebook/ingest/tidbits.py)):

```sql
CREATE TABLE tidbits (
    id              TEXT PRIMARY KEY,   -- stable slug: 'lakeshire-...', 'rpg-subzone-69', 'gt-...'
    entity_type     TEXT NOT NULL,      -- zone | dungeon | subzone | npc
    entity_key      TEXT NOT NULL,      -- area ID or NPC ID, as in fact_cards
    text            TEXT NOT NULL,      -- one or two sentences
    source_kind     TEXT NOT NULL,      -- quest_text | book | npc_line | item_text | wiki_* | derivative
    source_ref      TEXT NOT NULL,      -- row or section: 'quest 131', 'page_text 797'
    source_url      TEXT NOT NULL,
    license         TEXT NOT NULL,
    era             TEXT NOT NULL,      -- classic | rpg ('later' tidbits are never built)
    obscurity       INTEGER NOT NULL,   -- 1..3
    source_quest_id INTEGER,            -- quest whose text this comes from, if any
    context         TEXT,               -- for quotes: who says it, or where it is written
    quote           INTEGER NOT NULL DEFAULT 0  -- 1: the game's own words
);
CREATE INDEX tidbits_entity ON tidbits(entity_type, entity_key);
```

Hand-written wiki tidbits live in [`data/seed/tidbits.json`](../data/seed/tidbits.json), and
hand-written game-text tidbits in `data/local/tidbits.json`, which git ignores (D-29). Both were
written in a Duet session from candidate game text and wiki sections, each checked against the place's fact
card so it adds something. RPG tidbits from the wiki are dropped when the page they come from no
longer backs that entity's lore.

## Narration

Each narration stays two or three sentences. The picker
([`lorebook/tidbitpick.py`](../companion/lorebook/tidbitpick.py)) adds **one** tidbit, at most, to
the Location and NPC prompts (Inspect has none), in place of one fact:

1. Collect tidbits for the NPC and the subzone (NPC chat), or the subzone and the zone or dungeon
   (Location).
2. Drop `later` tidbits, and any whose `source_quest_id` is in the player's active quest list
   (the strip sends 20), since the player can read that text now.
3. Drop tidbits shown in the last `tidbit_memory` narrations (default 20), kept in a small seen
   list on disk (`tidbits_seen_path`).
4. Pick the highest obscurity left; break ties by the one seen least recently, then the most
   specific (NPC, then subzone, then zone), then by ID, so the choice stays deterministic.
5. If none is left, narrate from the fact card alone.

A tidbit counts as seen only when its narration is shown (or its plain-text fallback), not when the
prompt is built, so a prewarmed narration and the request that follows pick the same one and the
cache still matches. Its source URL joins the narration's sources, and the fallback text lists it.

The prompt tells the model how to use it:

- our words: "A deep cut (work it into one sentence; you may reword it but add nothing)";
- RPG: "A tale travellers tell (work it in as hearsay…)";
- a quote, narrated: "A deep cut, from the book "…": "…" (retell it in a few words of your own;
  add nothing)";
- a quote, in NPC chat when the NPC said it: "Something you have said before (you may echo it, in
  a few words)".
