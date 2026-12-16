# Coverage

What the lorebook covers with wiki lore and fact cards, and the plan for reaching the whole
Classic-era world. The zone list itself is [`data/seed/coverage.json`](../data/seed/coverage.json);
the reasons for the test set are in [`DECISIONS.md`](../DECISIONS.md) (D-20).

Quests, NPCs and zones from Questie already cover the whole game. What coverage adds per zone is
wiki lore, authored fact cards, synthetic subzones Questie lacks, and resolution fixtures.

## Adding a zone

1. Add it to `data/seed/coverage.json`, with any in-game subzones Questie lacks under
   `extra_subzones` (city districts, dungeon rooms), named as the zone's wiki page names them.
2. Add game states for it to `companion/tests/fixtures/game_states.json`, then re-cut the data
   slice: `python scripts/make_fixture_slice.py`.
3. Scrape and rebuild: `python scripts/build_db.py --scrape` (cached pages are not fetched again).
4. Write fact cards for its zone, subzone and NPC pages into `data/seed/fact_cards.json` (see SPEC.md
   "Data"), rebuild, and run `python scripts/coverage.py` until every fixture resolves.

## Covered now

Run `python scripts/coverage.py --db data/lorebook.sqlite` for current counts.

## Plan for the whole world

The Classic-era world in the database is 50 outdoor zones and cities and 25 dungeon, raid and
battleground maps (`scripts/coverage.py` counts them), with about 1,000 subzones and 12,300 NPCs.

**Scraping** is cheap: at the polite rate of one page every 1.5 seconds, each zone costs its zone
page, its subzones and up to `max_npcs` NPC pages. The whole world at 40 NPCs a zone is about 4,100
pages, under two hours. Every NPC would be about 13,000 pages, five to six hours.

**Fact cards** are the slow part: they are written from each page by hand (D-15). Cards for every
zone and subzone are about 1,100; NPC cards come for the NPCs with real wiki lore, and the rest
get a card built at query time from Questie data.

Proposed waves, each one an edit to the coverage list plus fixtures and cards:

1. **Test set** (this change): 18 places covering both factions, cities, dungeons and a raid.
2. **The other starting zones and capitals:** Dun Morogh, Mulgore, Ironforge, Darnassus, Thunder
   Bluff, each city with its districts.
3. **Levels 10 to 30:** Darkshore, Loch Modan, Silverpine Forest, Ashenvale, Stonetalon Mountains,
   Wetlands, Hillsbrad Foothills, Duskwood, Thousand Needles, with Shadowfang Keep, The Stockade,
   Gnomeregan and Razorfen Kraul.
4. **Levels 30 to 50:** Alterac Mountains, Arathi Highlands, Desolace, Dustwallow Marsh, Badlands,
   Swamp of Sorrows, The Hinterlands, Feralas, Tanaris, with Razorfen Downs, Uldaman, Maraudon,
   Zul'Farrak and the Sunken Temple.
5. **Levels 50 to 60:** Searing Gorge, Burning Steppes, Blasted Lands, Un'Goro Crater, Felwood,
   Azshara, Western and Eastern Plaguelands, Winterspring, Silithus, Moonglade, Deadwind Pass, with
   Blackrock Spire, Dire Maul, Scholomance, Stratholme and the raids.
6. **Forever additions and battlegrounds:** Forever-only zones in Questie's data (for example
   Riverglades and Mount Hyjal) once their wiki pages are checked, and the battlegrounds.

## Known gaps

- Onyxia's Lair, Zul'Farrak's instance map and the Ruins of Ahn'Qiraj are missing from Questie's
  zone data, so they can't resolve yet. Zul'Gurub is an outdoor area of Stranglethorn Vale there.
- Questie lists no rooms for Scarlet Monastery's wings, Blackrock Depths, Wailing Caverns, Ragefire
  Chasm or Molten Core; those resolve to the instance alone until their subzone text is known.
- City district names come from the wiki, not a client. They need checking in game.
