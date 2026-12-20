# Lore library

How the lore the overlay shows is written, filed and found: the schema, the resolver, the inspect
query, and the rules for writing snippets. Part of [`SPEC.md`](../SPEC.md); the decision is D-40.

The overlay no longer asks a model to write prose. Lore is written ahead of time as short
**snippets**, filed against **entities**, and picked by a deterministic **resolver**. The local model
has one job left: when Inspect points at something the game doesn't name, it says what that is, as
a small JSON object held to a schema. Location and NPC never call it.

## Concepts

| Term | Meaning |
|---|---|
| Entity | One thing a player can meet or ask about: a place, a kind of creature, a plant, an object, a person, a group, a topic. |
| Snippet | Two or three sentences of lore about one entity, from one angle, with its sources. |
| Facet | The angle a snippet takes: `biology`, `ecology`, `history`, `legend`, `belief`, `faction`, `trade`, `geography`, `naming`, `hazard`, `rumor`, `craft`. |
| Query | What a trigger asks for: an entity (or only a kind of thing), the facets wanted, and a few words on what was seen. |
| Ladder | The rungs the resolver walks for a query, from the most specific snippets to the most general. |
| Seen list | The snippets (and tidbits) shown lately; nothing on it is picked again while anything fresh is left. |

## Files

```
data/lore/<zone-slug>/entities.json        the zone's entities
data/lore/<zone-slug>/snippets/<group>.json snippets, one file per group (places, fauna, flora, peoples, history...)
```

One folder per zone; groups are only for authors (the build reads every file). The pilot is
`data/lore/stranglethorn-vale/`. `scripts/build_db.py` loads them into the database (tables
`lib_entities`, `lib_names`, `lib_npcs`, `lib_snippets`) and stops on any problem;
`python -m lorebook.ingest.library --check` checks the files alone.

### Entity

```json
{"id": "stv/tigers", "kind": "creature", "name": "Stranglethorn tigers", "parent": "stv/big-cats",
 "npcs": ["Stranglethorn Tiger", "Elder Stranglethorn Tiger"], "aliases": [], "where": [],
 "related": [{"to": "stv/nesingwary", "rel": "hunted by"}],
 "summary": "Striped jungle tigers of the northern vale."}
```

| Field | Meaning |
|---|---|
| `id` | Lower-case words joined by `/` or `-`, prefixed with the zone (`stv/...`). Never reused for something else. |
| `kind` | `place`, `structure`, `creature`, `plant`, `mineral`, `object`, `person`, `group` or `topic`. |
| `name` | What the player would call it. Also counts as a hovered name. |
| `parent` | The next broader entity. The tree runs zone → places and topics → things in them. |
| `area` | Places only: the zone or subzone name (as the zone data spells it) this place stands for. Every area with that name in the zone binds to it. |
| `where` | Subzone names it is found in; empty means anywhere in the zone. Limits the inspect query's list and the "kind" rung. |
| `npcs` | NPC names (as Questie spells them) that are this entity. Their IDs resolve at build time, in the zone first; their names count as hovered names. `npc_ids` adds IDs by hand. |
| `aliases` | Other names a tooltip shows for it: herb nodes, objects (`"Giant Clam"`, `"Altar of the Tides"`). |
| `related` | Links to other entities (`rel` is a free label such as `rival of`, `hunted by`). The resolver walks them both ways. |
| `summary` | One line on what it is. The inspect query sees it; players don't. |

### Snippet

```json
{"id": "stv-basilisks-crystals", "about": "stv/basilisks", "also": ["stv/singing-crystals"],
 "facets": ["biology"], "obscurity": 3,
 "text": "Stranglethorn's basilisks eat the singing crystals of the hills...",
 "sources": ["https://warcraft.wiki.gg/wiki/Basilisk"],
 "source_kind": "wiki", "era": "classic", "where": []}
```

| Field | Meaning |
|---|---|
| `id` | Unique across the library, lower-case with `-`; start it with the zone prefix. |
| `about` | The one entity it is about. |
| `also` | Other entities it names; a query for one of them finds it on the "mentions" rung. |
| `facets` | One to three angles, the main one first. |
| `obscurity` | 1 what most players know, 2 something a curious player might find, 3 a deep cut. |
| `text` | 40 to 360 characters, our own words, no quotation marks. |
| `sources` | warcraft.wiki.gg page URLs it rests on; the overlay credits them. |
| `source_kind` | `wiki` (the pages say it) or `derivative` (our extrapolation from them; needs `basis`). Never game text. |
| `basis` | Derivative only: what it is drawn from, in a sentence. The journal shows it. |
| `era` | `classic` (default) or `rpg` (from an "In the RPG" section; told as hearsay). |
| `where` | Subzone names it only makes sense in; empty means wherever its entity is. |

## The resolver

A query names an entity, or only a kind of thing (`creature`, `plant`, `person`, `structure`,
`object`, `mineral`, `terrain`, `water`), plus the facets wanted. The ladder, most specific first:

1. **entity**: snippets about it.
2. **mentions**: snippets that name it in `also`.
3. **related**: snippets about entities linked to it, and about its children.
4. **broader**: snippets about its parent, then the parent's parent, and so on.
5. **kind**: with no entity, snippets about things of that kind found in this subzone (then the zone).
6. **place**: snippets about the subzone's place entity, then its ancestors up to the zone.

Snippets whose `where` excludes this subzone are dropped. The resolver takes the first rung with a
snippet not on the seen list; inside it, the best facet match, then the higher obscurity, then the
one shown longest ago, then the ID. When everything is on the seen list, it takes the one shown
longest ago, the more specific rung first. The same query and seen list always give the same pick;
variety comes from the seen list (`tidbit_memory` narrations, default 20), so asking about the same
tiger again walks from tiger lore to Nesingwary's hunt to the jungle cats before anything repeats.

What each trigger asks:

| Trigger | Query | Shows |
|---|---|---|
| Location | The subzone's place entity; history, legend, geography, faction, belief, rumor. | That snippet, an aside (another facet, from the entity, mentions or related rungs only, never a repeat), and a line on a quest close by. |
| NPC | The entity that lists the NPC; faction, history, rumor, belief, legend. | One snippet. |
| Inspect | The hovered creature or named object, if the library files it; otherwise the inspect query's answer. | One snippet, titled with what was seen. |

Zones the library doesn't cover yet show their deepest unseen tidbit, or their fact card's first
lines, with no model call ([`tidbits.md`](tidbits.md)).

## The inspect query

The addon sends, with every Inspect, the NPC ID of a creature under the cursor and a 24-bit hash
of the name its tooltip shows (herbs, chests, signs and creatures all have one; see
[`spec/protocol.md`](spec/protocol.md)). The companion resolves, in order:

1. a hovered creature's NPC ID, or the target's when nothing was hovered, to an entity's `npcs`;
2. the name hash to an entity's name, aliases or NPC names (one found in this subzone first);
3. otherwise the name hash to any NPC or object name in the database (`hover_names`), so the model
   is told what the game calls it.

Only when 1 and 2 fail does it ask the model. With a name, the query is text only, to the text
model; without one, it sends the tight and wide screenshot crops to the vision model. Either way it
lists the entities that could be here (`Library.candidates`: this zone's non-place entities found in
this subzone first, at most 40, with their summaries) and asks for:

```json
{"subject": "<one of the listed ids, or none>", "kind": "plant|creature|person|structure|object|mineral|terrain|water|unknown",
 "facets": ["one to three facets"], "what": "a few plain words"}
```

The request carries the schema as `response_format` (`json_schema`), which llama-server turns into
a grammar, so the reply can only be that object; 80 tokens at most, temperature 0.1. The reply
becomes a query for the resolver. If the model fails, or answers later than `inspect_timeout`
(default 10 s), the place's own lore shows with a note. Zones without a library skip the query.

## Writing snippets

The goal (Reif, 2026-12-16): tell players things they might not know about what is around them.
Peculiar tidbits, deep cuts. Every snippet should pass these:

- **Not on screen already.** Nothing a quest log, a quest giver's text, a tooltip or the Vocalize
  addon already tells the player. "Kill ten raptors for Nesingwary" is on screen; "raptors are
  lethal at eight months, says Nesingwary's son" is not.
- **One idea, short.** Two or three sentences, under 360 characters. A Location shows two snippets,
  so each must stand alone.
- **Our own words, never game text.** No quotations, and nothing copied from quest, book, gossip or
  item text: Blizzard's words stay out of the repo and the public build (D-29). Paraphrasing a fact
  a wiki page reports is fine; credit the page.
- **True to the sources, Classic-era.** Nothing that happens after the Classic era (Cataclysm's
  Sundering, the Zandalari invasion, later expansions). Don't invent events. Extrapolation is fine
  when marked `derivative` with its `basis` (D-30).
- **Specific.** Name the thing: a snippet that could be said of any jungle is not worth filing.
- **Filed where it will be asked for.** `about` is the most specific entity the snippet is really
  about; put others it names in `also`. A snippet about why basilisks have crystal spines is about
  the basilisks and also about the singing crystals, not about the zone.

### Filing conventions

- Each zone gets a root place entity, place entities for every subzone worth a word, topic entities
  for its history, fauna, flora and peoples, and leaves under them.
- An entity worth inspecting gets two to four snippets with different facets, so a second look
  says something new. Every entity needs at least one snippet about it or naming it (a test checks).
- Map every NPC name a player can target or hover to an entity: rank-and-file mobs to their group or
  creature family, named NPCs to their own entity when they have lore, otherwise to their group.
- Map every gatherable or clickable object with a tooltip to an entity through `aliases`.
- About a third of a zone's snippets should be obscurity 3.
- Keep entity IDs stable; snippet IDs too (the seen list stores them).

### Scaling up

The pilot, Stranglethorn Vale, has 109 entities and 164 snippets. A zone round:

1. Fetch the zone's wiki pages and the pages of its creatures, plants, factions and people
   (`WikiClient` with the shared cache; the scraper's rules apply).
2. List the zone's NPCs and objects (`npcs` and `objects` tables, zone ID) and group them into
   entities.
3. Write `entities.json`, then snippets group by group, citing the pages.
4. Run `python -m lorebook.ingest.library --check`, then the tests, then rebuild the database and
   watch the build's warnings for NPC names that didn't resolve.

## Open questions

- Should snippets that quote or closely follow game text be allowed in local builds only, like
  game-text tidbits (D-27), with a `data/local/lore/` folder?
- Should the Location aside favour things found in the subzone (its children) over more snippets
  about the place itself?
