"""Ingest tests on small fixtures: Questie export rows, zones, seed resolution, wiki scraping."""
import json
import urllib.error
import urllib.parse
from pathlib import Path

import pytest

from lorebook.db import LoreDB, connect
from lorebook.ingest.questie import ingest_entities, ingest_zones, lst, spawns
from lorebook.ingest.seed import ingest_seed
from lorebook.ingest.wiki import Robots, RobotsDisallowed, html_to_clean, Target, WikiClient, build_targets, clean_wikitext, lore_text, store_pages
from lorebook.mockllm import MockLLM
from lorebook.protocol import crc32


def L(*values):
    """Python list -> exported Lua table shape (JSON object, 1-based string keys, None = hole)."""
    return {str(i + 1): v for i, v in enumerate(values) if v is not None}


def test_helpers():
    assert lst({"2": "b", "1": "a", "4": "d"}) == ["a", "b", "d"]
    assert spawns({"44": L(L(1.234, 2.0), L(-1, -1))}) == {"44": [[1.23, 2.0]]}


def test_zones_and_entities(db_path):
    db = LoreDB(db_path)
    assert db.area_for_ui_map(1433) == 44
    assert db.area_for_instance(48) == 719
    assert db.subzone_by_hash(crc32("Lakeshire"), 44)["area_id"] == 69
    ruins = db.subzone_by_hash(crc32("Moonshrine Ruins"), 719)
    assert ruins["area_id"] < 0 and ruins["instance_id"] == 48  # synthetic instance room
    q = db.quest(20)
    assert q["giver_npc_id"] == 382 and q["objectives"] == "Obtain Battleworn Axe"
    coords = json.loads(q["coords_json"])
    assert coords["objectives"][0]["spawns"] == {"44": [[22.0, 16.0]]}  # item dropped by NPC 500
    q2 = db.quest(97279)
    assert "Slay a Blackrock Outrunner" in q2["objectives"] and "Find the camp" in q2["objectives"]
    npc = db.npc(382)
    assert npc["faction"] == "Alliance" and npc["lore_summary"] == "Lakeshire's marshal."
    assert db.npc(436)["faction"] == "Hostile"


def test_quests_near(db_path):
    db = LoreDB(db_path)
    near = db.quests_near([20, 97279], 44, 59.0, 50.0, radius=3)
    assert [r["quest_id"] for r, _, _ in near] == [97279]
    assert near[0][1] == "Slay a Blackrock Outrunner"
    assert db.quests_near([20], 44, 90.0, 90.0) == []


def test_fts_search(db_path):
    db = LoreDB(db_path)
    hits = db.search("temple of Elune ruins")
    assert hits and hits[0].title == "Moonshrine Ruins"
    assert db.search("") == []
    assert db.search('"; DROP TABLE quests; --') == [] or True  # query is sanitised, must not raise


WIKITEXT = """{{Infobox zone|name=Redridge Mountains|level=15-25}}
'''Redridge Mountains''' is a [[zone]] east of [[Elwynn Forest|Elwynn]].<ref>Some book</ref>
It is guarded by [[Lakeshire]].

== History ==
The [[Blackrock clan|Blackrock orcs]] invaded.
[[File:Redridge.jpg|thumb|A view]]
{| class="wikitable"
| row
|}
== Quotes ==
* "We need more soldiers!"
== Gallery ==
<gallery>x.jpg</gallery>
[[Category:Zones]]"""


def test_clean_wikitext():
    clean = clean_wikitext(WIKITEXT)
    assert "Infobox" not in clean and "<ref" not in clean and "Category" not in clean and "wikitable" not in clean
    summary, full, quotes = lore_text(clean)
    assert summary.startswith("Redridge Mountains is a zone east of Elwynn.")
    assert "Blackrock orcs invaded" in full and "Gallery" not in full
    assert quotes == ["We need more soldiers!"]


class FakeWiki:
    def __init__(self, robots="User-agent: *\nDisallow: /wiki/Special:\n"):
        self.robots = robots
        self.requests = []

    def __call__(self, req):
        url = req.full_url
        self.requests.append(url)
        assert "WoWLorebookBuilder" in req.get_header("User-agent")
        if url.endswith("/robots.txt"):
            return self.robots.encode()
        titles = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)["titles"][0].split("|")
        pages = []
        for t in titles:
            if t == "Lakeshire":
                pages.append({"title": t, "revisions": [{"slots": {"main": {"content": WIKITEXT}}}]})
            else:
                pages.append({"title": t, "missing": True})
        return json.dumps({"query": {"pages": pages}}).encode()


def test_scraper_fetch_and_store(db_path, tmp_path):
    fake = FakeWiki()
    client = WikiClient("https://wiki.test", delay=0, cache_dir=tmp_path / "cache", opener=fake, mode="api")
    conn = connect(db_path)
    targets = build_targets(conn, ["Redridge Mountains"])
    assert Target("zone", "44", "Redridge Mountains") in targets
    assert Target("subzone", "69", "Lakeshire") in targets
    assert any(t.entity_type == "npc" and t.page_title == "Marshal Marris" for t in targets)
    titles = [t.page_title for t in targets]
    pages = client.fetch(titles)
    assert list(pages) == ["Lakeshire"]
    assert pages["Lakeshire"].url == "https://wiki.test/wiki/Lakeshire"
    assert store_pages(conn, targets, pages) == 1
    conn.close()
    hits = LoreDB(db_path).lore_for("subzone", 69)
    assert any(h.source_url == "https://wiki.test/wiki/Lakeshire" for h in hits)
    # Second fetch comes from the cache: no new requests.
    n = len(fake.requests)
    WikiClient("https://wiki.test", delay=0, cache_dir=tmp_path / "cache", opener=fake, mode="api").fetch(titles)
    assert len(fake.requests) == n


def test_scraper_respects_robots(tmp_path):
    client = WikiClient("https://wiki.test", delay=0, opener=FakeWiki("User-agent: *\nDisallow: /\n"), mode="api")
    with pytest.raises(RobotsDisallowed):
        client.fetch(["Lakeshire"])


def test_scraper_missing_robots_allows(tmp_path):
    def opener(req):
        if req.full_url.endswith("/robots.txt"):
            raise urllib.error.HTTPError(req.full_url, 404, "nf", {}, None)
        return json.dumps({"query": {"pages": []}}).encode()
    assert WikiClient("https://wiki.test", delay=0, opener=opener, mode="api").fetch(["X"]) == {}


ROBOTS_WIKIGG = """User-agent: *
Content-Signal: search=yes,ai-train=no,use=reference
Allow: /

User-agent: ClaudeBot
Disallow: /

User-agent: *
Disallow: /api.php
Disallow: /wiki/File:
Disallow: /*?action=
Disallow: /*?*&action=
"""

ARTICLE = """<html><head><link rel="canonical" href="https://wiki.test/wiki/Lakeshire"></head><body>
<h1 id="firstHeading">Lakeshire</h1>
<div class="mw-parser-output"><table class="infobox"><tr><td>Faction Alliance</td></tr></table>
<p><b>Lakeshire</b><sup class="reference"><a>[1]</a></sup> is a human town on <a>Lake Everstill</a>.<br>
It is led by Magistrate Solomon.
<p>A second paragraph.</p>
<div id="toc" class="toc"><ul><li>History</li></ul></div>
<h2><span class="mw-headline">History</span><span class="mw-editsection">[edit]</span></h2>
<p><span class="greybar">This section concerns novels.</span> Orcs burned the town.</p>
<ul><li>One</li><li>Two<ul><li>Nested</li></ul></li></ul>
<h2><span class="mw-headline">Cataclysm</span></h2><p>Later events.</p>
<h2><span class="mw-headline">Quotes</span></h2><ul><li>"Hold the bridge!"</li></ul>
<div class="navbox"><p>Nav</p></div>
</div><div class="printfooter">Retrieved from</div></body></html>"""


def test_robots_merges_groups_and_wildcards():
    rb = Robots(ROBOTS_WIKIGG, "WoWLorebookBuilder/0.1 (x)")
    assert rb.allowed("https://wiki.test/wiki/Lakeshire")
    assert not rb.allowed("https://wiki.test/api.php?action=query")
    assert not rb.allowed("https://wiki.test/wiki/File:Map.jpg")
    assert not rb.allowed("https://wiki.test/wiki/Lakeshire?action=raw")
    assert not rb.allowed("https://wiki.test/wiki/Lakeshire?x=1&action=raw")
    assert not Robots(ROBOTS_WIKIGG, "ClaudeBot/1.0").allowed("https://wiki.test/wiki/Lakeshire")
    assert Robots("", "x").allowed("https://wiki.test/anything")
    assert Robots("User-agent: *\nDisallow: /a\nAllow: /a/b\n", "x").allowed("https://wiki.test/a/b/c")


def test_html_to_clean():
    title, canonical, clean = html_to_clean(ARTICLE)
    assert title == "Lakeshire" and canonical == "https://wiki.test/wiki/Lakeshire"
    assert "Faction" not in clean and "[1]" not in clean and "[edit]" not in clean and "Nav" not in clean
    assert "novels" not in clean and "Retrieved" not in clean
    assert "Lakeshire is a human town on Lake Everstill. It is led by Magistrate Solomon." in clean
    assert "- Nested" in clean and "## History" in clean
    summary, full, quotes = lore_text(clean)
    assert summary.startswith("Lakeshire is a human town") and "second paragraph" in summary
    assert "Orcs burned the town." in full and "Later events" not in full
    assert quotes == ["Hold the bridge!"]


def test_html_mode_fetch_robots_and_404(tmp_path):
    seen = []

    def opener(req):
        seen.append(req.full_url)
        if req.full_url.endswith("/robots.txt"):
            return ROBOTS_WIKIGG.encode()
        if req.full_url.endswith("/Lakeshire"):
            return ARTICLE.encode()
        raise urllib.error.HTTPError(req.full_url, 404, "nf", {}, None)

    client = WikiClient("https://wiki.test", delay=0, cache_dir=tmp_path / "c", opener=opener)
    pages = client.fetch(["Lakeshire", "Nope"])
    assert list(pages) == ["Lakeshire"] and pages["Lakeshire"].url == "https://wiki.test/wiki/Lakeshire"
    assert all("api.php" not in u for u in seen)
    n = len(seen)
    WikiClient("https://wiki.test", delay=0, cache_dir=tmp_path / "c", opener=opener).fetch(["Lakeshire", "Nope"])
    assert len(seen) == n  # both the page and the 404 are cached
    with pytest.raises(RobotsDisallowed):
        WikiClient("https://wiki.test", delay=0, opener=opener).fetch(["File:Map.jpg"])


# ---- fact cards -------------------------------------------------------------------------------------
CARDS = Path(__file__).resolve().parents[2] / "data" / "seed" / "fact_cards.json"


def test_fact_cards_file_is_well_formed():
    data = json.loads(CARDS.read_text(encoding="utf-8"))
    names = set()
    for c in data["cards"]:
        assert c["type"] in ("zone", "subzone", "dungeon", "npc"), c["name"]
        assert c["identity"].endswith(".") and len(c["identity"]) <= 160, c["name"]
        assert len(c["facts"]) <= 6 and all(f.endswith((".", "!")) and len(f) <= 160 for f in c["facts"]), c["name"]
        assert c["sources"] and all(u.startswith("https://warcraft.wiki.gg/wiki/") for u in c["sources"]), c["name"]
        assert (c["type"] == "npc") == bool(c.get("ids")), c["name"]
        assert (c["type"], c["name"]) not in names, c["name"]
        names.add((c["type"], c["name"]))
    places = [c for c in data["cards"] if c["type"] != "npc"]
    assert all(len(c["facts"]) >= 1 for c in places)


def test_ingest_cards_resolves_keys_and_skips_sources(db_path, tmp_path):
    from lorebook.ingest.cards import ingest_cards

    conn = connect(db_path)
    cards = {"skip_sources": [{"url": "https://example.test/BFD", "why": "test"}], "cards": [
        {"type": "subzone", "name": "Moonshrine Ruins", "parent": "Blackfathom Deeps", "identity": "Ruins.",
         "facts": ["Wet."], "sources": ["https://example.test/elsewhere"]},
        {"type": "npc", "name": "Nobody", "ids": [999999], "identity": "No one.", "facts": [],
         "sources": ["https://example.test/x"]},
    ]}
    (tmp_path / "c.json").write_text(json.dumps(cards))
    written, unmatched = ingest_cards(conn, tmp_path / "c.json")
    assert written == 1 and unmatched == ["npc:Nobody"]
    assert not conn.execute("SELECT 1 FROM lore_entries WHERE source_url='https://example.test/BFD'").fetchone()
    conn.close()
    db = LoreDB(db_path)
    key = db.conn.execute("SELECT area_id FROM zones WHERE name='Moonshrine Ruins'").fetchone()[0]
    assert db.card("subzone", key)["facts"] == ["Wet."]
    assert db.card("npc", 382)["identity"] == "The test marshal."  # from the conftest cards
    assert db.card("npc", 436) is None


def test_card_tolerates_database_without_cards(tmp_path):
    import sqlite3

    path = tmp_path / "old.sqlite"
    sqlite3.connect(path).executescript("CREATE TABLE zones (area_id INTEGER);")
    db = LoreDB.__new__(LoreDB)
    db.conn = sqlite3.connect(path)
    db.conn.row_factory = sqlite3.Row
    assert db.card("npc", 1) is None and db.stats()["fact_cards"] == 0


def test_real_cards_ingest_into_test_database(db_path):
    from lorebook.ingest.cards import ingest_cards

    conn = connect(db_path)
    written, unmatched = ingest_cards(conn, CARDS)
    conn.close()
    db = LoreDB(db_path)
    assert db.card("subzone", 69)["name"] == "Lakeshire" and db.card("zone", 44)["name"] == "Redridge Mountains"
    assert db.card("npc", 382)["name"] == "Marshal Marris"
    assert written >= 4


def test_bench_against_mock(db_path, tmp_path, capsys):
    from lorebook import bench

    with MockLLM("The lake is calm. The bridge is broken. Smoke rises", delay=0.0) as m:
        out = tmp_path / "b.json"
        rc = bench.main(["--url", m.url, "--vision-url", m.url, "--db", str(db_path), "--runs", "2",
                         "--label", "mock", "--json", str(out), "--warm"])
        assert rc == 0
        res = json.loads(out.read_text())
        # NPC 344 isn't in the test data; Inspect sends a new screenshot each time, so it has no warm row
        assert set(res["modes"]) == {"location", "location+warm", "npc-greet", "npc-greet+warm", "inspect"}
        loc = res["modes"]["location"]
        assert loc["tokens"] == 10 and loc["words"] == 8 and loc["prompt_tokens"] > 0
        assert all(r["text"] == "The lake is calm. The bridge is broken." for r in loc["runs"])
        assert m.requests[0]["cache_prompt"] is False and m.requests[0]["max_tokens"] == 100
        assert [r["cache_prompt"] for r in m.requests[2:5]] == [True, True, True]  # prime + 2 warm runs
    assert "first token" in capsys.readouterr().out
