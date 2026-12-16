"""Tidbits: public and local builds, game-text quotes, the picker and the prompts (docs/tidbits.md)."""
import json
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from lorebook.context import ContextBuilder
from lorebook.db import LoreDB, connect
from lorebook.ingest import gametext, tidbits
from lorebook.ingest.questie import ingest_entities, ingest_zones
from lorebook.ingest.wiki import Page, Target, store_pages
from lorebook.protocol import GameState, Mode, crc32
from lorebook.tidbitpick import SeenList, Tidbit, pick

FIXTURES = Path(__file__).parent / "fixtures"
REPO = Path(__file__).resolve().parents[2]
DUMP = FIXTURES / "classic_db_slice.sql"

LAKESHIRE = GameState(counter=1, mode=Mode.LOCATION, ui_map_id=1433, player_x=0.60, player_y=0.50,
                      subzone_hash=crc32("Lakeshire"), quests=(97279,))


def tb(id, etype, key, text, kind="wiki_rpg", era="rpg", obscurity=3, quest=None, quote=0, context="",
       license="CC BY-SA 3.0"):
    return {"id": id, "entity_type": etype, "entity_key": str(key), "text": text, "source_kind": kind,
            "source_ref": f"ref {id}", "source_url": f"https://example.test/{id}", "license": license, "era": era,
            "obscurity": obscurity, "source_quest_id": quest, "context": context, "quote": quote}


BLIZZ = gametext.LICENSE
SEED = [
    tb("wiki-lake", "subzone", 69, "Travellers say the lake was dug by a giant."),
    tb("game-marris", "npc", 382, "Marris keeps a secret ledger.", kind="quest_text", era="classic",
       obscurity=2, quest=20, license=BLIZZ),
    tb("game-book", "zone", 44, "A book says the hills were once a sea.", kind="book", era="classic", license=BLIZZ),
    tb("later-one", "zone", 44, "Much later the town changed.", kind="wiki_history", era="later"),
    tb("nowhere", "zone", 4242, "An unknown place.", kind="wiki_rpg"),
]


# ---- reading the dump --------------------------------------------------------------------------
def test_read_dump_maps_columns_and_unescapes():
    t = gametext.read_dump(DUMP)
    q = {r["entry"]: r for r in t["quest_template"]}
    assert set(q) == {20, 97279, 900}
    assert "MinLevel" not in q[20] and q[20]["Title"] == "Blackrock Menace"
    assert q[97279]["OfferRewardText"] is None
    assert q[900]["OfferRewardText"].startswith("The Moon Guard never answered Thalindra's letters")
    assert t["npc_text"][0]["text0_0"].endswith("Marris's bridge fell.")
    assert [b[:3] for b in gametext.books(t)] == [("book", 1, "A Lakeshire Chronicle"), ("item_text", 3, "Worn Note")]
    assert "Redridge Mountains" in gametext.books(t)[0][3]  # follows next_page


def test_sentences_and_scoring():
    s = gametext.sentences("Marris owes you, $N. These axes were forged in the fires of Blackrock Spire, far "
                           "beyond the Burning Steppes. It cost 12 gold.$B$BShort one.")
    assert s == ["These axes were forged in the fires of Blackrock Spire, far beyond the Burning Steppes."]
    assert gametext.score("Bring the axes of Blackrock Spire to Marshal Marris in Lakeshire.") == 0  # an instruction
    assert gametext.score("I can train you in the skills of the Stormwind guard, for a little gold.") == 0  # shop talk
    assert gametext.score(s[0]) > 0


def test_gametext_tidbits_from_dump(db_path):
    conn = connect(db_path)
    rows = gametext.gametext_tidbits(conn, gametext.read_dump(DUMP))
    got = {(r["entity_type"], r["entity_key"], r["source_kind"]): r for r in rows}
    assert set(got) == {("npc", "382", "quest_text"), ("npc", "382", "npc_line"), ("npc", "436", "npc_line"),
                        ("subzone", "69", "book"), ("zone", "44", "book"), ("zone", "331", "item_text"),
                        ("zone", "719", "quest_text")}
    done = got[("npc", "382", "quest_text")]
    assert done["text"] == "These axes were forged in the fires of Blackrock Spire, far beyond the Burning Steppes."
    assert done["context"] == 'Marshal Marris, on finishing "Blackrock Menace"' and done["source_quest_id"] == 20
    assert done["obscurity"] == 2 and done["quote"] == 1 and done["era"] == "classic"
    assert got[("npc", "382", "npc_line")]["text"].startswith("The Blackrock orcs")  # not the trainer's line
    assert got[("npc", "436", "npc_line")]["text"].startswith("Our warchief")  # via broadcast_text
    assert got[("subzone", "69", "book")]["context"] == 'the book "A Lakeshire Chronicle"'
    assert got[("zone", "719", "quest_text")]["source_quest_id"] == 900
    # a quest in the same zone (Wayward Weapons, Redridge) is not quoted for Lakeshire; nothing keeps a $ code
    assert not any("watchtower" in r["text"] or "$" in r["text"] for r in rows)
    assert all(tidbits.is_game_text(r) and r["license"] == BLIZZ for r in rows)
    assert len({r["id"] for r in rows}) == len(rows)
    assert gametext.gametext_tidbits(conn, gametext.read_dump(DUMP)) == rows  # deterministic


# ---- public and local builds ------------------------------------------------------------------
@pytest.fixture()
def public_db(tmp_path, build_dir) -> Path:
    """The test world as a public build loads it: no quest log text."""
    path = tmp_path / "public.sqlite"
    conn = connect(path)
    ingest_zones(conn, build_dir / "zones.json")
    ingest_entities(conn, build_dir, game_text=False)
    conn.close()
    return path


def _report(path) -> dict:
    conn = connect(path, readonly=True)
    try:
        return tidbits.game_text_report(conn)
    finally:
        conn.close()


def test_public_entities_leave_out_quest_log_text(public_db):
    db = LoreDB(public_db)
    q, q2 = db.quest(20), db.quest(97279)
    assert q["text"] is None and q["objectives"] == "Obtain Battleworn Axe"
    assert q2["text"] is None and q2["objectives"].splitlines() == ["Slay Blackrock Outrunner", "Explore the area"]
    assert not any(_report(public_db).values())


def test_report_finds_quest_log_text(db_path):
    found = _report(db_path)  # the shared fixture loads quests as a local build does
    assert found["quest text"] == 2 and found["objective labels"] == 2  # "Slay a ...", "Find the camp"
    conn = connect(db_path)
    with pytest.raises(tidbits.PublicBuildError, match="quest text"):
        tidbits.set_mode(conn, local=False)


def test_public_ingest_leaves_game_text_out(public_db):
    conn = connect(public_db)
    written, held, unresolved = tidbits.ingest(conn, SEED, local=False)
    assert (written, held, unresolved) == (1, 2, ["nowhere"])  # 'later' is never built
    assert [r["id"] for r in conn.execute("SELECT id FROM tidbits")] == ["wiki-lake"]
    tidbits.set_mode(conn, local=False)
    conn.close()
    ok, report = tidbits.verify(public_db)
    assert ok and "build=public" in report and '"tidbits": 0' in report
    assert tidbits.main(["--verify", str(public_db), "--public"]) == 0


def test_derivative_tidbits_are_public_and_cite_their_basis(public_db):
    conn = connect(public_db)
    ours = tb("derived-lake", "subzone", 69, "Our own reading of the sources.", kind="derivative", era="classic")
    assert tidbits.is_derivative(ours) and not tidbits.is_game_text(ours)
    assert tidbits.ingest(conn, [ours], local=False)[0] == 1
    row = conn.execute("SELECT source_kind, quote FROM tidbits WHERE id='derived-lake'").fetchone()
    assert tuple(row) == ("derivative", 0)  # told apart from what a page states (D-30)
    with pytest.raises(ValueError, match="cite its basis"):
        tidbits.ingest(conn, [{**ours, "id": "uncited", "source_ref": ""}], local=False)
    conn.close()


def test_local_build_puts_the_game_text_back(public_db):
    conn = connect(public_db)
    tidbits.ingest(conn, SEED, local=False)
    added = tidbits.add_game_text(conn, SEED, Path("unused"), dump=DUMP, progress=lambda *_: None)
    assert added == {"hand-written": 2, "quoted": 7, "quests": 2, "npc quotes": 2}
    tidbits.set_mode(conn, local=True)
    conn.close()
    db = LoreDB(public_db)
    assert db.quest(20)["text"] == "Gather the stolen axes for the marshal. Talk to him in town."
    assert db.quest(97279)["objectives"].splitlines() == ["Outrunner driven off", "Explore the area"]
    coords = json.loads(db.quest(97279)["coords_json"])
    assert coords["objectives"][0]["text"] == "Outrunner driven off"
    assert json.loads(db.npc(382)["quotes_json"]) == [
        "The Blackrock orcs came down from the Burning Steppes the summer Marris's bridge fell."]  # not the trainer
    ok, report = tidbits.verify(public_db)
    assert ok and "build=local" in report and '"tidbits": 9' in report
    assert tidbits.main(["--verify", str(public_db)]) == 0
    assert tidbits.main(["--verify", str(public_db), "--public"]) == 1  # a local build is never fit to publish


def test_local_tidbits_script(public_db, tmp_path):
    conn = connect(public_db)
    tidbits.set_mode(conn, local=False)
    conn.close()
    seed = tmp_path / "tidbits.json"
    seed.write_text(json.dumps({"tidbits": SEED}))
    out = tmp_path / "local.sqlite"
    script = str(REPO / "scripts" / "local_tidbits.py")
    run = subprocess.run([sys.executable, script, "--db", str(public_db), "--out", str(out), "--seed", str(seed),
                          "--dump", str(DUMP)], capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stderr
    assert "2 hand-written, 7 quoted, 2 quests, 2 npc quotes" in run.stdout
    ok, report = tidbits.verify(out)
    assert ok and "build=local" in report
    assert tidbits.main(["--verify", str(public_db), "--public"]) == 0  # --out leaves the original alone
    # without the hand-written file, the rest still goes in
    run = subprocess.run([sys.executable, script, "--db", str(public_db), "--out", str(out), "--seed",
                          str(tmp_path / "missing.json"), "--dump", str(DUMP)], capture_output=True, text=True,
                         timeout=60)
    assert run.returncode == 0 and "0 hand-written, 7 quoted" in run.stdout


def test_public_build_with_game_text_fails(public_db):
    conn = connect(public_db)
    tidbits.ingest(conn, SEED, local=True)
    with pytest.raises(tidbits.PublicBuildError, match="tidbits"):
        tidbits.set_mode(conn, local=False)
    # a database marked public that somehow holds game text fails verification too
    conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('build', 'public')")
    conn.commit()
    conn.close()
    assert tidbits.verify(public_db)[0] is False
    assert tidbits.main(["--verify", str(public_db)]) == 1


def test_wiki_speech_stays_out_of_public_builds(public_db):
    clean = ("Marris guards the town.\n## Biography\nHe was a soldier.\n## Quotes\n- Hold the line!\n"
             "## Gossip\nWhat brings you here?\n## Adventure Guide\nThe game's own words.")
    pages = {"Marshal Marris": Page(title="Marshal Marris", url="https://example.test/Marris", clean=clean)}
    targets = [Target("npc", "382", "Marshal Marris")]
    conn = connect(public_db)
    assert store_pages(conn, targets, pages, quotes=False) == 1
    full = conn.execute("SELECT full_text FROM lore_entries").fetchone()[0]
    assert "He was a soldier." in full and "What brings" not in full and "own words" not in full
    assert conn.execute("SELECT quotes_json FROM npcs WHERE npc_id=382").fetchone()[0] is None
    assert not any(tidbits.game_text_report(conn).values())
    store_pages(conn, targets, pages)  # local builds keep the wiki's copies of NPC speech
    assert conn.execute("SELECT quotes_json FROM npcs WHERE npc_id=382").fetchone()[0] == '["Hold the line!"]'
    assert tidbits.game_text_report(conn)["npc quotes"] == 1
    # a database built before these sections were skipped is caught too
    conn.execute("UPDATE lore_entries SET full_text = full_text || '\n\nGossip\nWhat brings you here?'")
    assert tidbits.game_text_report(conn)["lore sections"] == 1


def test_verify_a_database_without_tidbits(db_path):
    ok, report = tidbits.verify(db_path)
    assert ok and "build=unknown" in report
    assert tidbits.main(["--verify", str(db_path), "--public"]) == 1


def test_rpg_tidbits_from_wiki_pages(db_path):
    clean = ("Intro text.\n## History\nOld history.\n## In the RPG\n- a list item\n"
             "Lakeshire's founders were said to keep a hidden shrine beneath the town hall. "
             "Its bell was cast from a captured orc axe. A third sentence that would run the tidbit too long "
             "for a narration, and so it is left out of what the lorebook keeps for the town and its people.\n## Notes\nA note.")
    assert tidbits.rpg_text(clean) == ("Lakeshire's founders were said to keep a hidden shrine beneath the town "
                                       "hall. Its bell was cast from a captured orc axe.")
    assert tidbits.rpg_text("## History\nNothing about the RPG here.") == ""
    page = Page(title="Lakeshire", url="https://example.test/Lakeshire", wikitext="", clean=clean)
    targets = [Target("subzone", "69", "Lakeshire"), Target("zone", "44", "Lakeshire")]
    rows = tidbits.rpg_tidbits(targets, {"Lakeshire": page})
    assert [(r["id"], r["era"], r["obscurity"], r["source_kind"]) for r in rows] == [
        ("rpg-subzone-69", "rpg", 3, "wiki_rpg"), ("rpg-zone-44", "rpg", 3, "wiki_rpg")]
    assert not any(tidbits.is_game_text(r) for r in rows)
    conn = connect(db_path)
    assert tidbits.ingest(conn, rows + SEED[:1], local=False)[0] == 3
    # Redridge's lore comes from another page, so Lakeshire's RPG section does not belong to it;
    # hand-written tidbits were checked when written and stay
    assert tidbits.drop_unmatched_wiki(conn) == 1
    assert [r["id"] for r in conn.execute("SELECT id FROM tidbits ORDER BY id")] == ["rpg-subzone-69", "wiki-lake"]


def test_seed_tidbits_file_is_well_formed():
    rows = tidbits.load_seed(REPO / "data" / "seed" / "tidbits.json")
    assert rows and not any(tidbits.is_game_text(t) for t in rows)  # game text stays in data/local/ (D-29)
    assert len({t["id"] for t in rows}) == len(rows)
    for t in rows:
        assert t["entity_type"] in ("zone", "dungeon", "subzone", "npc"), t["id"]
        assert t["source_kind"] in tidbits.GAME_TEXT_KINDS + tidbits.WIKI_KINDS + tidbits.DERIVED_KINDS, t["id"]
        assert t["era"] in ("classic", "rpg", "later") and t["obscurity"] in (1, 2, 3), t["id"]
        assert t["text"] and t["source_url"].startswith("https://") and t["license"], t["id"]
        # anything drawn from game text says so in its license, so public builds can leave it out
        assert tidbits.is_game_text(t) == ("blizzard" in t["license"].lower()), t["id"]


# ---- picking ----------------------------------------------------------------------------------
def _local_db(db_path, rows):
    conn = connect(db_path)
    tidbits.ingest(conn, rows, local=True)
    conn.close()
    return LoreDB(db_path)


PLACE = [("place", ("subzone",), 69), ("place", ("zone", "dungeon"), 44)]


def test_pick_prefers_obscure_then_unseen_then_specific(db_path):
    db = _local_db(db_path, [
        tb("a-plain", "subzone", 69, "A well-known fact about the lake town.", era="classic", obscurity=1),
        tb("b-deep", "zone", 44, "A deep cut about the mountains, from far away.", era="classic", obscurity=3),
        tb("c-deep", "subzone", 69, "A deep cut about the lake, from an old book.", era="classic", obscurity=3),
        tb("d-later", "subzone", 69, "Something from a later expansion.", era="later", obscurity=3),
    ])
    assert pick(db, PLACE).id == "c-deep"  # equal obscurity: the subzone beats the zone
    seen = SeenList(memory=1)
    seen.mark("c-deep")
    assert pick(db, PLACE, seen=seen).id == "b-deep"  # seen lately: skipped
    seen.mark("b-deep")
    assert pick(db, PLACE, seen=seen).id == "c-deep"  # c is back, and seen longer ago than b
    assert pick(db, [("place", ("subzone",), 9999)]) is None


def test_pick_skips_text_from_an_open_quest(db_path):
    db = _local_db(db_path, [
        tb("q-open", "npc", 382, "From the quest the player has open.", era="classic", obscurity=3, quest=20),
        tb("q-other", "npc", 382, "From another quest.", era="classic", obscurity=2, quest=97279),
    ])
    levels = [("npc", ("npc",), 382)]
    assert pick(db, levels, active_quests=(20,)).id == "q-other"
    assert pick(db, levels, active_quests=()).id == "q-open"


def test_seen_list_persists_and_trims(tmp_path):
    path = tmp_path / "seen.json"
    seen = SeenList(path, memory=2, keep=3)
    for t in ("a", "b", "c", "a", "d"):
        seen.mark(t)
    again = SeenList(path, memory=2, keep=3)
    assert again.ids == ["c", "a", "d"] and again.recent() == {"a", "d"}
    assert again.age("d") == 0 and again.age("c") == 2 and again.age("zzz") > 1000
    (tmp_path / "bad.json").write_text("{not json")
    assert SeenList(tmp_path / "bad.json").ids == []


def test_tidbit_lines():
    quote = Tidbit("x", "The bridge fell in the spring.", 2, "classic", "u", "Marshal Marris", True, "npc")
    assert quote.line("character").startswith("Something you have said before")
    assert quote.line("narrator").startswith('A deep cut, from Marshal Marris: "The bridge fell')
    assert quote.plain() == '"The bridge fell in the spring." (Marshal Marris)'
    assert Tidbit("y", "Hearsay.", 3, "rpg", "u").line("narrator").startswith("A tale travellers tell")
    assert Tidbit("z", "Ours.", 3, "classic", "u").line("narrator").startswith("A deep cut (work it into one")


# ---- prompts ----------------------------------------------------------------------------------
def test_location_prompt_weaves_in_one_tidbit(db_path):
    db = _local_db(db_path, [tb("lake", "subzone", 69, "Travellers say the lake was dug by a giant.")])
    seen = SeenList(memory=5)
    cb = ContextBuilder(db, seen=seen)
    p = cb.location(LAKESHIRE)
    text = p.messages[1]["content"]
    assert "A tale travellers tell" in text and "dug by a giant" in text
    assert p.tidbit_id == "lake" and "https://example.test/lake" in p.sources
    assert len(p.facts) == 7  # one fact makes room for the tidbit
    assert p.fallback.endswith("• Travellers say the lake was dug by a giant.")
    assert cb.location(LAKESHIRE).cache_key == p.cache_key  # building a prompt does not mark it seen
    seen.mark(p.tidbit_id)
    again = cb.location(LAKESHIRE)
    assert again.tidbit_id == "" and "travellers" not in again.messages[1]["content"].lower()
    assert len(again.facts) == 8


def test_npc_prompt_uses_the_npcs_own_tidbit(db_path):
    db = _local_db(db_path, [
        tb("marris-line", "npc", 382, "The orcs came down the summer the bridge fell.", kind="npc_line",
           era="classic", obscurity=1, quote=1, context="Marshal Marris", license=BLIZZ),
        tb("lake", "subzone", 69, "Travellers say the lake was dug by a giant.")])
    seen = SeenList()
    cb = ContextBuilder(db, seen=seen)
    st = replace(LAKESHIRE, mode=Mode.NPC, npc_id=382)
    first = cb.npc(st, "Any news?")
    assert first.tidbit_id == "lake"  # highest obscurity first, across the NPC and the subzone
    seen.mark("lake")
    p = cb.npc(st, "Any news?")
    text = p.messages[1]["content"]
    assert p.tidbit_id == "marris-line"
    assert 'Something you have said before (you may echo it, in a few words): "The orcs came down' in text
    assert cb.location(LAKESHIRE).tidbit_id == ""  # the NPC's own line is not used for the place


def test_prompts_without_a_tidbits_table_are_unchanged(db_path):
    p = ContextBuilder(LoreDB(db_path)).location(LAKESHIRE)
    assert p.tidbit_id == "" and len(p.facts) == 8
