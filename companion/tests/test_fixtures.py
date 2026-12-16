"""Place and NPC resolution across the test zones (data/seed/coverage.json), from game states in
fixtures/game_states.json against a slice of the real Questie data (fixtures/world_slice)."""
import json
from pathlib import Path

import pytest

from lorebook.db import LoreDB, connect
from lorebook.ingest.coverage import add_extra_subzones, check_case, load_coverage
from lorebook.ingest.questie import ingest_entities, ingest_zones
from lorebook.ingest.seed import ingest_seed

FIXTURES = Path(__file__).parent / "fixtures"
ROOT = Path(__file__).resolve().parents[2]
COVERAGE = ROOT / "data" / "seed" / "coverage.json"
CASES = json.loads((FIXTURES / "game_states.json").read_text(encoding="utf-8"))["cases"]


@pytest.fixture(scope="module")
def world_db(tmp_path_factory) -> LoreDB:
    path = tmp_path_factory.mktemp("world") / "world.sqlite"
    conn = connect(path)
    ingest_zones(conn, FIXTURES / "world_slice" / "zones.json")
    ingest_entities(conn, FIXTURES / "world_slice")
    added, missing = add_extra_subzones(conn, load_coverage(COVERAGE).extra_subzones)
    assert added and not missing
    ingest_seed(conn, ROOT / "data" / "seed" / "lore_seed.json")
    conn.close()
    return LoreDB(path)


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_game_state_resolves(world_db, case):
    assert check_case(world_db, case) == []


def test_every_coverage_zone_has_a_fixture():
    zones = set(load_coverage(COVERAGE).zones)
    covered = {c["expect"]["zone"] for c in CASES}
    assert zones <= covered, f"zones without a fixture: {sorted(zones - covered)}"


def test_coverage_sets_and_extra_subzones(tmp_path):
    assert load_coverage(COVERAGE, ["prototype"]).zones == ["Redridge Mountains", "Blackfathom Deeps"]
    conn = connect(tmp_path / "x.sqlite")
    ingest_zones(conn, FIXTURES / "world_slice" / "zones.json")
    extra = {"Stormwind City": ["The Canals", "Valley of Heroes"], "Undercity": ["The Canals"], "Nowhere": ["X"]}
    added, missing = add_extra_subzones(conn, extra)
    # Valley of Heroes is already in the zone data; The Canals gets one row per city
    assert (added, missing) == (2, ["Nowhere"])
    rows = conn.execute("SELECT p.name FROM zones z JOIN zones p ON p.area_id=z.parent_area_id "
                        "WHERE z.name='The Canals' ORDER BY p.name").fetchall()
    assert [r[0] for r in rows] == ["Stormwind City", "Undercity"]
    assert add_extra_subzones(conn, extra)[0] == 0  # idempotent
