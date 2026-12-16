"""Shared fixtures: a tiny Questie export and a lore database built from it."""
import json
from pathlib import Path

import pytest

from lorebook.db import connect
from lorebook.ingest.cards import ingest_cards
from lorebook.ingest.questie import ingest_entities, ingest_zones
from lorebook.ingest.seed import ingest_seed


def L(*values):
    """Python list -> exported Lua table shape (JSON object, 1-based string keys, None = hole)."""
    return {str(i + 1): v for i, v in enumerate(values) if v is not None}


@pytest.fixture()
def build_dir(tmp_path: Path) -> Path:
    def row(i, r):
        return json.dumps({"id": i, "row": r})
    quests = [
        row(20, L("Blackrock Menace", L(L(382)), L(L(382)), 18, 21, 77, None,
                  L("Bring 10 Battleworn Axes to Marshal Marris in Lakeshire."), None, L(None, None, L(L(3014))),
                  *([None] * 6), 44)),
        row(97279, L("Wayward Weapons", L(L(382)), L(L(382)), 1, 3, None, None, L("Recover the weapons."),
                     L("Find the camp", {"44": L(L(50.0, 50.0))}), L(L(L(436, "Slay a Blackrock Outrunner"))),
                     *([None] * 6), 44)),
    ]
    npcs = [
        row(382, L("Marshal Marris", 1, 1, 25, 25, 0, {"44": L(L(28.41, 48.97))}, None, 44, L(20, 97279),
                   L(20, 97279), 12, "A", None, 2)),
        row(436, L("Blackrock Outrunner", 1, 1, 20, 21, 0, {"44": L(L(60.0, 50.0), L(-1, -1))}, None, 44,
                   None, None, 40, None, None, 0)),
        row(500, L("Gnoll Raider", 1, 1, 18, 18, 0, {"44": L(L(22.0, 16.0))}, None, 44, None, None, 38, None,
                   None, 0)),
    ]
    items = [row(3014, L("Battleworn Axe", L(500)))]
    (tmp_path / "quest.jsonl").write_text("\n".join(quests))
    (tmp_path / "npc.jsonl").write_text("\n".join(npcs))
    (tmp_path / "item.jsonl").write_text("\n".join(items))
    (tmp_path / "object.jsonl").write_text("")
    zones = {
        "zoneLookup": {"0": {"44": "Redridge Mountains", "69": "Lakeshire"},
                       "1": {"331": "Ashenvale"},
                       "48": {"719": "Blackfathom Deeps"}},
        "areaIdToUiMapId": {"44": 1433, "331": 1440, "719": 221},
        "subZoneToParentZone": {"69": 44},
        "instanceIdToAreaId": {"48": 719},
    }
    (tmp_path / "zones.json").write_text(json.dumps(zones))
    return tmp_path


@pytest.fixture()
def db_path(tmp_path: Path, build_dir: Path) -> Path:
    path = tmp_path / "lore.sqlite"
    conn = connect(path)
    ingest_zones(conn, build_dir / "zones.json")
    ingest_entities(conn, build_dir)
    seed = {"retrieved_at": "2026-12-16", "entries": [
        {"entity_type": "subzone", "name": "Lakeshire", "parent": "Redridge Mountains", "title": "Lakeshire",
         "source_url": "https://example.test/Lakeshire", "summary": "A lakeside town.", "full_text": "Lakeshire text."},
        {"entity_type": "subzone", "name": "Moonshrine Ruins", "parent": "Blackfathom Deeps",
         "title": "Moonshrine Ruins", "source_url": "https://example.test/BFD", "summary": "Flooded ruins.",
         "full_text": "Ruins of a temple to Elune."},
        {"entity_type": "npc", "name": "Marshal Marris", "title": "Marshal Marris",
         "source_url": "https://example.test/Marris", "summary": "Lakeshire's marshal.", "full_text": "Marris text."},
    ]}
    (tmp_path / "seed.json").write_text(json.dumps(seed))
    loaded, unresolved = ingest_seed(conn, tmp_path / "seed.json")
    assert loaded == 3 and not unresolved
    cards = {"cards": [
        {"type": "subzone", "name": "Lakeshire", "parent": "Redridge Mountains",
         "identity": "A lakeside town of the test.", "facts": ["Fact L1.", "Fact L2.", "Fact L3.", "Fact L4."],
         "mood": ["quiet", "besieged"], "people": [], "hook": "Hook L.",
         "sources": ["https://example.test/Lakeshire"]},
        {"type": "zone", "name": "Redridge Mountains", "identity": "Test mountains.",
         "facts": ["Fact R1.", "Fact R2.", "Fact R3."], "mood": ["green"], "people": [], "hook": "",
         "sources": ["https://example.test/Redridge"]},
        {"type": "npc", "name": "Marshal Marris", "ids": [382], "identity": "The test marshal.",
         "facts": ["Marris fact 1."], "mood": [], "people": [], "hook": "",
         "sources": ["https://example.test/Marris"]},
    ]}
    (tmp_path / "cards.json").write_text(json.dumps(cards))
    written, unmatched = ingest_cards(conn, tmp_path / "cards.json")
    assert written == 3 and not unmatched
    conn.close()
    return path


