# Tidbits

The plan for deep-cut lore: short, sourced facts that tell players what the screen doesn't.
Fact cards ([SPEC.md](../SPEC.md) "Data") describe a place; tidbits add what most players never
read. Nothing here is built yet. Sample tidbits are in
[`data/seed/tidbits_sample.json`](../data/seed/tidbits_sample.json); the choices behind this plan
are in [`DECISIONS.md`](../DECISIONS.md) (D-23).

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

A tidbit is one or two sentences, in our own words, that:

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

## Storage

A new table next to `fact_cards`, built from a seed file like the sample:

```sql
CREATE TABLE tidbits (
    id              TEXT PRIMARY KEY,   -- stable slug, e.g. 'lakeshire-effsee'
    entity_type     TEXT NOT NULL,      -- zone | subzone | npc | object | item
    entity_key      TEXT NOT NULL,      -- area ID, NPC ID, ... as in fact_cards
    text            TEXT NOT NULL,      -- one or two sentences, our own words
    source_kind     TEXT NOT NULL,      -- quest_text | book | npc_line | item_text | wiki_rpg | wiki_history
    source_ref      TEXT NOT NULL,      -- row or section: 'quest 131', 'page_text 797'
    source_url      TEXT NOT NULL,
    license         TEXT NOT NULL,
    era             TEXT NOT NULL,      -- classic | rpg | later
    era_note        TEXT,               -- why a tidbit is 'later'
    obscurity       INTEGER NOT NULL,   -- 1..3
    source_quest_id INTEGER             -- quest whose text this comes from, if any
);
CREATE INDEX tidbits_entity ON tidbits(entity_type, entity_key);
```

Writing tidbits: a script lists candidate game text for a zone (books and speech that mention its
places and NPCs, quests given or ended there, and quests elsewhere that name it), and the wiki's
notes and RPG sections from the cache. A Duet session then writes the tidbits from those
candidates, as with fact cards, checking each against the zone's fact card so it adds something.

## Narration

Each narration stays two or three sentences. The picker adds **one** tidbit, at most, to the
prompt, beside the fact card's identity line and what is on screen:

1. Collect tidbits for the target NPC, then the subzone, then the zone.
2. Drop `later` tidbits, and any whose `source_quest_id` is in the player's active quest list
   (the strip sends 20), since the player can read that text now.
3. Drop tidbits used in the last 20 narrations, kept in a small seen list on disk.
4. Pick the highest obscurity left; break ties by the one seen least recently, then by ID, so the
   choice stays deterministic.
5. If none is left, narrate from the fact card alone, as now.

The prompt gives the model the tidbit as a fact to weave in, after one clause of what the player
sees, for example: "Lakeshire's docks are quiet. Dockmaster Baren swears the murlocs came up from
the sea because something frightened them." The model may reword the tidbit but not add to it.
