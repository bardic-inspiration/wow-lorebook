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

Counts from `python scripts/coverage.py` on the build of 2026-12-17. Subzones and NPCs are
those Questie places in the zone; NPC pages are capped at 40 a zone.

| Zone | Lore | Card | Subzones (lore / cards) | NPCs (lore / cards) |
|---|---|---|---|---|
| Redridge Mountains | yes | yes | 16 (16 / 16) | 145 (39 / 39) |
| Blackfathom Deeps | yes | yes | 5 (5 / 5) | 65 (39 / 39) |
| Elwynn Forest | yes | yes | 27 (24 / 24) | 223 (31 / 31) |
| Teldrassil | yes | yes | 25 (18 / 18) | 162 (37 / 37) |
| Durotar | yes | yes | 30 (29 / 29) | 205 (36 / 36) |
| Tirisfal Glades | yes | yes | 28 (28 / 28) | 271 (33 / 33) |
| Stormwind City | yes | yes | 10 (9 / 9) | 328 (39 / 39) |
| Orgrimmar | yes | yes | 6 (6 / 6) | 261 (38 / 38) |
| Undercity | yes | yes | 9 (7 / 7) | 236 (39 / 39) |
| Westfall | yes | yes | 20 (18 / 18) | 136 (32 / 32) |
| The Barrens | yes | yes | 44 (36 / 36) | 382 (36 / 36) |
| Stranglethorn Vale | yes | yes | 45 (43 / 43) | 313 (39 / 39) |
| The Deadmines | yes | yes | 3 (2 / 2) | 25 (21 / 21) |
| Wailing Caverns | yes | yes | 0 (0 / 0) | 24 (19 / 19) |
| Ragefire Chasm | yes | yes | 0 (0 / 0) | 12 (11 / 11) |
| Scarlet Monastery | yes | yes | 0 (0 / 0) | 41 (34 / 34) |
| Blackrock Depths | yes | yes | 0 (0 / 0) | 28 (18 / 18) |
| Molten Core | yes | yes | 0 (0 / 0) | 54 (39 / 38) |
| Dun Morogh | yes | yes | 27 (25 / 25) | 234 (36 / 37) |
| Mulgore | yes | yes | 27 (18 / 18) | 192 (27 / 27) |
| Ironforge | yes | yes | 8 (8 / 8) | 233 (38 / 38) |
| Darnassus | yes | yes | 6 (6 / 6) | 165 (38 / 38) |
| Thunder Bluff | yes | yes | 4 (4 / 4) | 147 (39 / 39) |
| Darkshore | yes | yes | 17 (17 / 17) | 155 (37 / 37) |
| Loch Modan | yes | yes | 16 (16 / 16) | 154 (39 / 39) |
| Silverpine Forest | yes | yes | 25 (24 / 24) | 142 (33 / 33) |
| Ashenvale | yes | yes | 42 (42 / 41) | 303 (29 / 28) |
| Stonetalon Mountains | yes | yes | 19 (18 / 18) | 130 (36 / 36) |
| Wetlands | yes | yes | 25 (25 / 25) | 216 (25 / 24) |
| Hillsbrad Foothills | yes | yes | 17 (16 / 15) | 173 (37 / 37) |
| Duskwood | yes | yes | 20 (18 / 18) | 166 (34 / 34) |
| Thousand Needles | yes | yes | 21 (18 / 18) | 154 (33 / 33) |
| Shadowfang Keep | yes | yes | 0 (0 / 0) | 33 (27 / 27) |
| The Stockade | yes | yes | 0 (0 / 0) | 11 (11 / 11) |
| Gnomeregan | yes | yes | 0 (0 / 0) | 63 (30 / 25) |
| Razorfen Kraul | yes | yes | 0 (0 / 0) | 41 (36 / 36) |
| Alterac Mountains | yes | yes | 20 (20 / 20) | 320 (31 / 30) |
| Arathi Highlands | yes | yes | 24 (20 / 20) | 154 (37 / 37) |
| Badlands | yes | yes | 17 (17 / 17) | 96 (37 / 37) |
| Swamp of Sorrows | yes | yes | 15 (14 / 14) | 100 (23 / 23) |
| The Hinterlands | yes | yes | 21 (21 / 21) | 150 (35 / 35) |
| Desolace | yes | yes | 21 (20 / 20) | 211 (35 / 35) |
| Dustwallow Marsh | yes | yes | 32 (26 / 26) | 197 (38 / 38) |
| Feralas | yes | yes | 34 (31 / 31) | 224 (31 / 31) |
| Tanaris | yes | yes | 25 (20 / 20) | 160 (34 / 34) |
| Razorfen Downs | yes | yes | 0 (0 / 0) | 26 (17 / 17) |
| Uldaman | yes | yes | 0 (0 / 0) | 39 (27 / 27) |
| Maraudon | yes | yes | 0 (0 / 0) | 42 (31 / 31) |
| Sunken Temple | yes | yes | 0 (0 / 0) | 86 (37 / 33) |
| Searing Gorge | yes | yes | 11 (11 / 11) | 83 (27 / 27) |
| Burning Steppes | yes | yes | 13 (13 / 13) | 99 (36 / 35) |
| Blasted Lands | yes | yes | 9 (9 / 9) | 90 (31 / 31) |
| Deadwind Pass | yes | yes | 10 (9 / 9) | 26 (0 / 0) |
| Western Plaguelands | yes | yes | 17 (17 / 17) | 136 (37 / 37) |
| Eastern Plaguelands | yes | yes | 37 (31 / 31) | 236 (37 / 36) |
| Un'Goro Crater | yes | yes | 11 (9 / 9) | 91 (33 / 33) |
| Felwood | yes | yes | 18 (18 / 18) | 118 (37 / 37) |
| Azshara | yes | yes | 29 (25 / 25) | 172 (32 / 31) |
| Winterspring | yes | yes | 17 (17 / 17) | 164 (30 / 30) |
| Moonglade | yes | yes | 4 (4 / 4) | 67 (12 / 12) |
| Silithus | yes | yes | 21 (21 / 21) | 153 (38 / 38) |
| Blackrock Spire | yes | yes | 1 (0 / 0) | 91 (40 / 40) |
| Dire Maul | yes | yes | 1 (0 / 0) | 86 (40 / 40) |
| Scholomance | yes | yes | 0 (0 / 0) | 48 (38 / 38) |
| Stratholme | yes | yes | 2 (2 / 2) | 75 (39 / 39) |
| Blackwing Lair | yes | yes | 0 (0 / 0) | 40 (24 / 23) |
| Ahn'Qiraj | yes | yes | 6 (0 / 0) | 56 (38 / 36) |
| Naxxramas | yes | yes | 0 (0 / 0) | 115 (39 / 39) |
| Warsong Gulch | yes | yes | 4 (2 / 2) | 0 (0 / 0) |
| Arathi Basin | yes | yes | 7 (2 / 2) | 21 (0 / 0) |
| Alterac Valley | yes | yes | 28 (28 / 28) | 189 (35 / 35) |
| Riverglades | yes | yes | 0 (0 / 0) | 275 (12 / 12) |
| Shen'dralas | yes | yes | 1 (1 / 1) | 54 (5 / 5) |
| Mount Hyjal | yes | yes | 0 (0 / 0) | 173 (15 / 15) |
| Zephras Isle | yes | yes | 0 (0 / 0) | 306 (27 / 27) |

| Classic-era world | Total | With wiki or seed lore | With an authored card |
|---|---|---|---|
| Zones and instances | 75 | 74 | 74 |
| Subzones | 1045 | 904 | 902 |
| NPCs | 12294 | 2253 | 2235 |

The database holds 3,259 wiki lore entries and 3,239 fact card rows, and all 97 fixtures resolve.
Rerun the script after a build for current counts.

## Plan for the whole world

The Classic-era world in the database is 50 outdoor zones and cities and 25 dungeon, raid and
battleground maps (`scripts/coverage.py` counts them), with about 1,000 subzones and 12,300 NPCs.

**Scraping** is cheap: at the polite rate of one page every 1.5 seconds, each zone costs its zone
page, its subzones and up to `max_npcs` NPC pages. The whole world at 40 NPCs a zone is about 4,100
pages, under two hours. Every NPC would be about 13,000 pages, five to six hours.

**Fact cards** are the slow part: they are written from each page by hand (D-15). Cards for every
zone and subzone are about 1,100; NPC cards come for the NPCs with real wiki lore, and the rest
get a card built at query time from Questie data. A wave of 13 to 18 places (about 600 to 830
cards and 200 to 300 tidbits) takes one session with the zones written side by side.

Proposed waves, each one an edit to the coverage list plus fixtures and cards:

1. **Test set** (done): 18 places covering both factions, cities, dungeons and a raid.
2. **The other starting zones and capitals** (done): Dun Morogh, Mulgore, Ironforge, Darnassus,
   Thunder Bluff, each city with its districts.
3. **Levels 10 to 30** (done): Darkshore, Loch Modan, Silverpine Forest, Ashenvale, Stonetalon
   Mountains, Wetlands, Hillsbrad Foothills, Duskwood, Thousand Needles, with Shadowfang Keep, The
   Stockade, Gnomeregan and Razorfen Kraul.
4. **Levels 30 to 50** (done): Alterac Mountains, Arathi Highlands, Desolace, Dustwallow Marsh,
   Badlands, Swamp of Sorrows, The Hinterlands, Feralas, Tanaris, with Razorfen Downs, Uldaman,
   Maraudon and the Sunken Temple. Zul'Farrak waits on Questie's zone data (Known gaps); its
   outdoor subzone in Tanaris has a card.
5. **Levels 50 to 60** (done): Searing Gorge, Burning Steppes, Blasted Lands, Un'Goro Crater, Felwood,
   Azshara, Western and Eastern Plaguelands, Winterspring, Silithus, Moonglade, Deadwind Pass, with
   Blackrock Spire, Dire Maul, Scholomance, Stratholme, Blackwing Lair, Ahn'Qiraj and Naxxramas.
   Onyxia's Lair and the Ruins of Ahn'Qiraj wait on Questie's zone data (Known gaps).
6. **Forever additions and battlegrounds** (done): Riverglades, Shen'dralas, Mount Hyjal and Zephras
   Isle, with Warsong Gulch, Arathi Basin and Alterac Valley. Forever-only content counts as in-world for
   these zones (D-36). The one Classic-era place left without a card is the placeholder area
   "Eastern Kingdoms", which holds NPCs Questie doesn't place in a zone.
7. **Forever dungeons** (next, not started): Krol'dok Stronghold, Blackmaw Hold, The Drowned City,
   Alcaz Prison, The Shaper's Terrace, The Hall of Thanes, the City of Dalaran and the Wetlands
   excavation site, once their wiki pages are checked.

## Known gaps

- Questie lists no subzones for Riverglades, Mount Hyjal or Zephras Isle, and only the Valley of
  Bones for Shen'dralas, so those zones resolve to the zone alone until their subzone names are added
  from the wiki and checked in game.
- Onyxia's Lair, Zul'Farrak's instance map and the Ruins of Ahn'Qiraj are missing from Questie's
  zone data, so they can't resolve yet. Zul'Gurub is an outdoor area of Stranglethorn Vale there.
- Questie lists no rooms for Scarlet Monastery's wings, Blackrock Depths, Wailing Caverns, Ragefire
  Chasm, Molten Core, Shadowfang Keep, The Stockade, Gnomeregan, Razorfen Kraul, Razorfen Downs,
  Uldaman, Maraudon, the Sunken Temple, Scholomance, Blackwing Lair or Naxxramas, and only one or
  two for Blackrock Spire and Dire Maul; those resolve to
  the instance alone until their subzone text is known.
- Many wiki pages for these dungeons now describe their Cataclysm rework (Shadowfang Keep, Razorfen
  Kraul, Razorfen Downs) or Season of Discovery additions (Gnomeregan, the Sunken Temple), and many
  zone pages describe the zone after Cataclysm. Their cards keep the Classic-era state only,
  so some boss cards are thin until the wiki's "(Classic)" pages are scraped too.
- Wiki pages and Questie can list Season of Discovery NPCs (IDs above 200000) beside Classic ones;
  cards name only the Classic IDs, and SoD-only pages are in `skip_sources`.
- City district names (Ironforge's and Darnassus's included) come from the wiki, not a client.
  They need checking in game.
