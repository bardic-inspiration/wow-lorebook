"""The lore library: the files' rules, the build, the resolver's ladder, and the Stranglethorn pilot
against the real zone data (docs/lore-library.md)."""
import json
from pathlib import Path

import pytest

from lorebook.context import Narrator, resolve_place
from lorebook.db import LoreDB, connect
from lorebook.ingest import tidbits
from lorebook.ingest.library import check_zone, index_hover_names, load_library, read_zone
from lorebook.ingest.questie import ingest_entities, ingest_zones
from lorebook.library import FACETS, KINDS, Library, PlaceRef, Query
from lorebook.protocol import GameState, Mode, crc32, hover_hash
from lorebook.tidbitpick import SeenList

from conftest import REDRIDGE_ENTITIES, REDRIDGE_SNIPPETS, write_library

ROOT = Path(__file__).resolve().parents[2]
LORE = ROOT / "data" / "lore"
FIXTURES = Path(__file__).parent / "fixtures"
STV = 1434


# ---- the files' rules ---------------------------------------------------------------------------
def test_check_zone_catches_broken_entries():
    ents = json.loads(json.dumps(REDRIDGE_ENTITIES))
    snips = json.loads(json.dumps(REDRIDGE_SNIPPETS))["snippets"]
    assert check_zone(ents, snips) == []
    ents["entities"].append({"id": "rr/Bad Id", "kind": "dragon", "name": "x", "parent": "nope", "summary": "s"})
    snips += [
        {"id": "bad-facet", "about": "rr", "facets": ["gossip"], "obscurity": 2, "text": "x" * 50,
         "sources": ["https://warcraft.wiki.gg/wiki/X"]},
        {"id": "bad-about", "about": "rr/nowhere", "facets": ["history"], "obscurity": 2, "text": "x" * 50,
         "sources": ["https://warcraft.wiki.gg/wiki/X"]},
        {"id": "game-text", "about": "rr", "facets": ["history"], "obscurity": 2, "text": "x" * 50,
         "sources": ["https://warcraft.wiki.gg/wiki/X"], "source_kind": "quest_text"},
        {"id": "quoted", "about": "rr", "facets": ["history"], "obscurity": 2,
         "text": 'He said "begone" and that was that, the tale goes on.', "sources": ["https://warcraft.wiki.gg/wiki/X"]},
        {"id": "no-basis", "about": "rr", "facets": ["history"], "obscurity": 2, "text": "x" * 50,
         "sources": ["https://example.test/X"], "source_kind": "derivative"},
    ]
    problems = "\n".join(check_zone(ents, snips))
    for want in ("rr/Bad Id: id must be", "kind 'dragon'", "parent nope", "bad-facet", "about rr/nowhere",
                 "game text never goes in data/lore", "quoted", "needs its basis", "warcraft.wiki.gg page URLs"):
        assert want in problems, want


def test_load_library_and_hover_names(db_path):
    db = LoreDB(db_path)
    lib = Library.from_conn(db.conn)
    assert len(lib.entities) == 8 and len(lib.snippets) == 14
    assert lib.entity_for_npc(382).id == "rr/marris" and lib.entity_for_npc(436).id == "rr/blackrock"
    place = PlaceRef(44, 69)
    assert lib.place_entity(place).id == "rr/lakeshire" and lib.place_entity(PlaceRef(44, None)).id == "rr"
    assert lib.entity_for_hover(hover_hash("Peacebloom"), place).id == "rr/peacebloom"
    assert lib.entity_for_hover(hover_hash("Marshal Marris"), place).id == "rr/marris"  # NPC names count too
    assert db.hover_name(hover_hash("Gnoll Raider")) == "Gnoll Raider" and db.hover_name(123) == ""
    assert lib.entities["rr/bridge"].where == (69,)


def test_load_library_reports_unknown_places_and_npcs(tmp_path, db_path):
    root = write_library(tmp_path / "lore2")
    ents = json.loads((root / "redridge-mountains" / "entities.json").read_text())
    ents["entities"][2]["where"] = ["Atlantis"]
    ents["entities"][3]["npcs"] = ["Nobody At All"]
    (root / "redridge-mountains" / "entities.json").write_text(json.dumps(ents))
    conn = connect(db_path)
    res = load_library(conn, root)
    assert any("where 'Atlantis' is not in Redridge Mountains" in p for p in res.problems)
    assert any("no NPC named 'Nobody At All'" in w for w in res.warnings)


def test_public_build_refuses_game_text_snippets(db_path):
    conn = connect(db_path)
    conn.execute("UPDATE lib_snippets SET source_kind='quest_text' WHERE id='rr-hills'")
    with pytest.raises(tidbits.PublicBuildError):
        tidbits.set_mode(conn, local=False)


# ---- the ladder ---------------------------------------------------------------------------------
def test_ladder_order_and_place_filter(db_path):
    lib = Library.from_conn(LoreDB(db_path).conn)
    rungs = lib.ladder(Query("rr/marris"), PlaceRef(44, 69))
    names = [n for n, _ in rungs]
    assert names[:3] == ["entity", "mentions", "related"] and names.count("broader") == 2
    assert [s.id for s in rungs[1][1]] == ["blackrock-camps"]
    # Away from Lakeshire, the bridge (found only there) is no inspect candidate
    away = {e.id for e in lib.candidates(PlaceRef(44, None))}
    assert "rr/bridge" not in away and "rr/peacebloom" in away


def test_pick_walks_out_from_the_entity_and_never_repeats_early(db_path):
    lib = Library.from_conn(LoreDB(db_path).conn)
    seen = SeenList(memory=50)
    place = PlaceRef(44, 69)
    order = []
    for _ in range(6):
        p = lib.pick(Query("rr/peacebloom", facets=("biology",)), place, seen)
        order.append((p.snippet.id, p.tier))
        seen.mark(p.snippet.id)
    assert order[:2] == [("peace-bees", "entity"), ("peace-tea", "entity")]
    assert order[2] == ("flora-hills", "broader") and len({o[0] for o in order}) == 6
    # everything shown: the one shown longest ago comes round again
    memory = SeenList(memory=50)
    for sid in lib.snippets:
        memory.mark(sid)
    assert lib.pick(Query("rr/peacebloom"), place, memory).snippet.id == "rr-hills"


# ---- the Stranglethorn pilot ------------------------------------------------------------------------
@pytest.fixture(scope="module")
def stv_db(tmp_path_factory) -> LoreDB:
    path = tmp_path_factory.mktemp("stv") / "stv.sqlite"
    conn = connect(path)
    ingest_zones(conn, FIXTURES / "world_slice" / "zones.json")
    ingest_entities(conn, FIXTURES / "world_slice")
    res = load_library(conn, LORE)
    assert res.problems == [], "\n".join(res.problems)
    assert "Stranglethorn Vale" in res.zones
    index_hover_names(conn)
    conn.close()
    return LoreDB(path)


def test_pilot_files_follow_the_rules():
    for folder in sorted(p for p in LORE.iterdir() if p.is_dir()):
        ents, snips, problems = read_zone(folder)
        assert problems == [] and check_zone(ents, snips) == [], folder.name
        assert {e["kind"] for e in ents["entities"]} <= set(KINDS)
        assert {f for s in snips for f in s["facets"]} <= set(FACETS)


def test_pilot_is_deep_enough(stv_db):
    lib = Library.from_conn(stv_db.conn)
    assert len(lib.snippets) >= 150 and len(lib.entities) >= 100
    # every entity has something to say, and most things have more than one angle
    silent = [e for e in lib.entities if e not in lib.about and e not in lib.mentions]
    assert silent == []
    places = [e for e in lib.entities.values() if e.kind == "place"]
    assert all(e.areas for e in places)
    assert sum(1 for s in lib.snippets.values() if s.obscurity == 3) >= 50


def state(subzone: str, **kw) -> GameState:
    return GameState(counter=1, ui_map_id=STV, subzone_hash=crc32(subzone), player_x=0.4, player_y=0.4, **kw)


def test_pilot_every_subzone_gets_its_own_lore(stv_db):
    lib = Library.from_conn(stv_db.conn)
    n = Narrator(stv_db, lib, SeenList(memory=20))
    for e in lib.entities.values():
        if e.kind != "place" or e.id == "stv":
            continue
        sub = stv_db.zone(e.areas[0])["name"]
        out = n.location(state(sub, mode=Mode.LOCATION))
        first = out.picks[0]
        assert first.tier in ("entity", "mentions", "related"), (sub, first.tier)


def test_pilot_inspects_in_one_place_differ(stv_db):
    """The point of the schema: pointing at different things in the same spot gives different lore,
    and pointing at the same thing again gives something new, not the same line."""
    lib = Library.from_conn(stv_db.conn)
    seen = SeenList(memory=30)
    n = Narrator(stv_db, lib, seen)
    st = state("Nesingwary's Expedition", mode=Mode.INSPECT)
    texts = {}
    for what in ("Kingsblood", "Liferoot", "Goldthorn", "Fadeleaf"):
        out = n.inspect(st, Query(lib.entity_for_hover(hover_hash(what), resolve_place(stv_db, st)).id))
        texts[what] = out.text
    assert len(set(texts.values())) == 4
    for kind in ("creature", "plant", "structure", "person"):
        assert n.inspect(st, Query(None, kind)).text
    shown = []
    for _ in range(6):
        out = n.inspect(st, Query("stv/tigers"))
        assert out.shown[0] not in shown
        shown += out.shown
        seen.mark(out.shown[0])
    tiers = [lib.snippets[s].about for s in shown]
    assert tiers[0] == "stv/tigers" and "stv/bangalash" in tiers  # its own lore, then the king of the tigers


def test_pilot_npcs_and_hover_names_resolve(stv_db):
    lib = Library.from_conn(stv_db.conn)
    n = Narrator(stv_db, lib, SeenList())
    place = resolve_place(stv_db, state("The Vile Reef"))
    assert lib.entity_for_hover(hover_hash("Giant Clam"), place).id == "stv/giant-clam"
    assert lib.entity_for_hover(hover_hash("Altar of the Tides"), place).id == "stv/altar-of-tides"
    # Baron Revilgaz (2496) and Hemet Nesingwary (715) are in the fixture slice
    out = n.npc(state("Booty Bay", mode=Mode.NPC, npc_id=2496))
    assert out.title == "Baron Revilgaz" and out.picks[0].entity.id == "stv/revilgaz"
    out = n.npc(state("Nesingwary's Expedition", mode=Mode.NPC, npc_id=715))
    assert out.picks[0].entity.id == "stv/nesingwary"
