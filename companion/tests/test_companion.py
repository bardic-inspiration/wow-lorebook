"""Companion tests: config, bio, llama.cpp client, prompt assembly, triggers and the Qt overlay."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import base64
import io
import time
from dataclasses import replace

import numpy as np
import pytest

from lorebook import bio as biomod
from lorebook import config as cfgmod
from lorebook.context import ContextBuilder, resolve_place
from lorebook.facts import sentences, tidy
from lorebook.db import LoreDB
from lorebook.llm import ChatClient, LLMError, image_part
from lorebook.mockllm import MockLLM
from lorebook.protocol import Flag, GameState, Mode, crc32

LAKESHIRE = GameState(counter=1, mode=Mode.LOCATION, ui_map_id=1433, player_x=0.60, player_y=0.50,
                      subzone_hash=crc32("Lakeshire"), quests=(20, 97279))


# ---- config / bio -------------------------------------------------------------------------------
def test_config_roundtrip(tmp_path):
    cfg = cfgmod.Config()
    cfg.text.url = "http://127.0.0.1:9000"
    cfg.font_size = 18
    path = tmp_path / "c.toml"
    path.write_text(cfgmod.dumps(cfg))
    back = cfgmod.load(path)
    assert back.text.url == "http://127.0.0.1:9000" and back.font_size == 18
    assert back.vision.url == cfgmod.Config().vision.url
    assert cfgmod.load(tmp_path / "missing.toml") == cfgmod.Config()


def test_bio(tmp_path):
    p = tmp_path / "bio.md"
    assert biomod.ensure(p) == biomod.TEMPLATE
    assert biomod.for_prompt(biomod.TEMPLATE) == ""  # untouched template adds nothing
    biomod.save(p, "Name: Brannoc\nA dwarf hunter from Dun Morogh.")
    assert "Brannoc" in biomod.for_prompt(biomod.load(p))
    assert len(biomod.for_prompt("x" * 9000)) == biomod.MAX_CHARS


# ---- llama.cpp client -----------------------------------------------------------------------------
def test_stream_tokens_and_request_shape():
    with MockLLM("one two three") as m:
        c = ChatClient(cfgmod.Endpoint(m.url, max_tokens=50))
        assert c.health()
        toks = list(c.stream([{"role": "user", "content": "hi"}]))
        assert toks == ["one ", "two ", "three"]
        req = m.requests[0]
        assert req["stream"] is True and req["max_tokens"] == 50 and req["messages"][0]["content"] == "hi"


def test_non_streaming_fallback_and_errors():
    with MockLLM("whole reply") as m:
        c = ChatClient(cfgmod.Endpoint(m.url))
        assert c.complete([{"role": "user", "content": "x"}], stream=False) == "whole reply"
    with MockLLM(status=500) as m:
        with pytest.raises(LLMError, match="500"):
            ChatClient(cfgmod.Endpoint(m.url)).complete([{"role": "user", "content": "x"}])
    dead = ChatClient(cfgmod.Endpoint("http://127.0.0.1:9", timeout=2))
    assert not dead.health()
    with pytest.raises(LLMError, match="cannot reach"):
        dead.complete([{"role": "user", "content": "x"}])


def test_image_part_downscales():
    part = image_part(np.full((2000, 3000, 3), 128, np.uint8), max_side=600)
    url = part["image_url"]["url"]
    assert url.startswith("data:image/jpeg;base64,")
    from PIL import Image
    im = Image.open(io.BytesIO(base64.b64decode(url.split(",", 1)[1])))
    assert max(im.size) == 600


# ---- facts ---------------------------------------------------------------------------------------
def test_tidy_trims_to_last_whole_sentence():
    assert tidy("You see the lake. It is calm and") == "You see the lake."
    assert tidy("Hello there.") == "Hello there."
    assert tidy('He said "go."') == 'He said "go."'
    assert tidy("  no punctuation at all  ") == "no punctuation at all"
    assert tidy("A. b c d e f g h i j k l m n o p") == "A. b c d e f g h i j k l m n o p"  # too little left


def test_sentences_skips_wiki_leftovers():
    text = "- For the other one, see elsewhere.\nShort.\nThe lake is wide and calm. Murlocs live below it! More"
    assert sentences(text, 2) == ["The lake is wide and calm.", "Murlocs live below it!"]


def test_stream_records_server_timings():
    with MockLLM("one two three four") as m:
        c = ChatClient(cfgmod.Endpoint(m.url, max_tokens=3))
        assert c.complete([{"role": "user", "content": "hi"}]) == "one two three"
        assert c.last_stats["timings"]["predicted_n"] == 3


def test_client_turns_thinking_off_and_keeps_the_reply_budget():
    with MockLLM("one two three") as m:
        old_config = ChatClient(cfgmod.Endpoint(m.url, max_tokens=400))  # an old config.toml
        old_config.complete([{"role": "user", "content": "hi"}], max_tokens=100)
        ChatClient(cfgmod.Endpoint(m.url, max_tokens=50)).complete([{"role": "user", "content": "hi"}], max_tokens=100)
        assert [r["max_tokens"] for r in m.requests] == [100, 50]
        assert m.requests[0]["chat_template_kwargs"] == {"enable_thinking": False}


def test_thinking_off_through_the_template_gives_the_answer():
    with MockLLM("The lake is calm.", thinking=50) as m:
        assert ChatClient(cfgmod.Endpoint(m.url)).complete([{"role": "user", "content": "hi"}]) == "The lake is calm."


def test_model_that_thinks_anyway_fails_at_once():
    with MockLLM("The lake is calm.", thinking=50, delay=0.05, honor_kwargs=False) as m:
        t0 = time.perf_counter()
        with pytest.raises(LLMError, match="--reasoning off"):
            ChatClient(cfgmod.Endpoint(m.url)).complete([{"role": "user", "content": "hi"}])
        assert time.perf_counter() - t0 < 1.0  # stopped at the first thinking token, not after 50


# ---- prompts ------------------------------------------------------------------------------------
def test_resolve_place(db_path):
    db = LoreDB(db_path)
    p = resolve_place(db, LAKESHIRE)
    assert (p.zone_area, p.subzone_name, p.label) == (44, "Lakeshire", "Lakeshire, Redridge Mountains")
    bfd = resolve_place(db, GameState(instance_id=48, ui_map_id=221, subzone_hash=crc32("Moonshrine Ruins"),
                                      flags=Flag.IN_INSTANCE))
    assert bfd.zone_name == "Blackfathom Deeps" and bfd.subzone_name == "Moonshrine Ruins" and bfd.in_instance
    assert resolve_place(db, GameState()).label == "somewhere in Azeroth"


def test_location_prompt(db_path):
    cb = ContextBuilder(LoreDB(db_path), "Name: Brannoc, a dwarf hunter.")
    p = cb.location(LAKESHIRE)
    text = p.messages[1]["content"]
    assert p.mode == Mode.LOCATION and not p.vision and p.title == "Lakeshire, Redridge Mountains"
    # fixed priority: subzone identity + 3 facts, nearby objective, zone identity + facts, hook; at most 8
    assert p.facts == ["A lakeside town of the test.", "Fact L1.", "Fact L2.", "Fact L3.",
                       'Close by, for "Wayward Weapons": Slay a Blackrock Outrunner.',  # (60,50) spawn
                       "Test mountains.", "Fact R1.", "Hook L."]
    assert "Fact L4." not in text and "Mood: quiet, besieged" in text
    assert "Brannoc" in text and "2 or 3 short sentences" in text
    assert "Lakeshire text." not in text  # wiki text is no longer sent
    assert p.sources == ["https://example.test/Lakeshire", "https://example.test/Redridge"]
    assert p.fallback.startswith("• A lakeside town of the test.\n• Fact L1.")
    assert "Classic-era" in p.messages[0]["content"] and "second person" in p.messages[0]["content"]
    assert len(text) < 1200


def test_location_prompt_is_deterministic_and_cache_keyed(db_path):
    cb = ContextBuilder(LoreDB(db_path))
    a, b = cb.location(LAKESHIRE), cb.location(LAKESHIRE)
    assert a.messages == b.messages and a.cache_key and a.cache_key == b.cache_key
    assert cb.location(replace(LAKESHIRE, quests=(20,))).cache_key != a.cache_key


def test_place_without_card_uses_first_lore_sentences(db_path):
    cb = ContextBuilder(LoreDB(db_path))
    st = GameState(instance_id=48, ui_map_id=221, subzone_hash=crc32("Moonshrine Ruins"), flags=Flag.IN_INSTANCE)
    p = cb.location(st)
    assert p.facts == ["Ruins of a temple to Elune."]
    assert "(inside a dungeon)" in p.messages[1]["content"]
    unknown = cb.location(GameState())
    assert unknown.facts and "knows little" in unknown.facts[0]


def test_npc_prompt_and_hidden_target(db_path):
    cb = ContextBuilder(LoreDB(db_path))
    st = replace(LAKESHIRE, mode=Mode.NPC, npc_id=382, quests=(20,))
    p = cb.npc(st, "Any news?", history=[("Hello", "Well met, citizen.")])
    text = p.messages[1]["content"]
    assert p.title == "Marshal Marris" and text.startswith("You are Marshal Marris. The test marshal.")
    assert "- Marris fact 1." in text
    assert '- The player is on "Blackrock Menace"' in text and "(they hand it in to you)" in text
    assert '- You can give the quest "Wayward Weapons": Slay a Blackrock Outrunner' in text
    assert "Player: Hello\nYou: Well met, citizen." in text
    assert "The player says: Any news?" in text and text.endswith("2 or 3 short sentences (under 60 words).")
    assert "Speak as the named character" in p.messages[0]["content"]
    assert p.sources == ["https://example.test/Marris"]
    hidden = cb.npc(replace(st, flags=Flag.TARGET_HIDDEN, npc_id=0))
    assert hidden.note and not hidden.messages and not hidden.cache_key
    assert cb.npc(replace(st, npc_id=999999)).note.startswith("This character is not")


def test_npc_without_card_gets_a_template_card(db_path):
    cb = ContextBuilder(LoreDB(db_path))
    p = cb.npc(replace(LAKESHIRE, mode=Mode.NPC, npc_id=436))
    assert p.facts[0].startswith("Blackrock Outrunner, level 20-21")
    assert p.messages[1]["content"].startswith("You are Blackrock Outrunner. Blackrock Outrunner, level 20-21")


def test_inspect_prompt_has_two_images(db_path):
    cb = ContextBuilder(LoreDB(db_path))
    img = np.zeros((300, 400, 3), np.uint8)
    p = cb.inspect(replace(LAKESHIRE, mode=Mode.INSPECT), img, img)
    content = p.messages[1]["content"]
    assert p.vision and [c["type"] for c in content] == ["text", "image_url", "image_url"]
    assert "Lakeshire" in content[0]["text"] and "A lakeside town of the test." in content[0]["text"]
    assert len(p.facts) <= 5 and not p.cache_key  # a fresh screenshot every time


# ---- triggers -----------------------------------------------------------------------------------
def test_trigger_detector():
    from lorebook.app import TriggerDetector

    now = [0.0]
    d = TriggerDetector(location_cooldown=90, clock=lambda: now[0])
    s = LAKESHIRE
    assert d.feed(s) is None                                   # first frame only primes
    assert d.feed(s) is None                                   # unchanged
    assert d.feed(replace(s, counter=2, mode=Mode.NPC)) == Mode.NPC
    assert d.feed(replace(s, counter=3)) == Mode.LOCATION      # first location: no cooldown yet
    now[0] = 10
    other = crc32("Three Corners")
    assert d.feed(replace(s, counter=4, subzone_hash=other)) is None   # auto trigger inside cooldown
    assert d.feed(replace(s, counter=5, subzone_hash=other)) == Mode.LOCATION  # asked again, same place
    now[0] = 200
    assert d.feed(replace(s, counter=6)) == Mode.LOCATION      # cooldown over
    assert d.feed(replace(s, counter=7, mode=Mode.IDLE)) is None


# ---- Qt -----------------------------------------------------------------------------------------
@pytest.fixture(scope="module")
def qapp():
    from PyQt6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def wait_for(qapp, cond, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        qapp.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    return False


def test_overlay_stream_lock_dismiss(qapp):
    from PyQt6.QtCore import Qt
    from lorebook.ui.widgets import NarrativeOverlay

    o = NarrativeOverlay(linger_seconds=0.2)
    o.begin("Lakeshire")
    assert o.isVisible() and o.click_through
    assert o.windowFlags() & Qt.WindowType.WindowTransparentForInput
    for t in ("A ", "quiet ", "town."):
        o.append(t)
    assert o.text == "A quiet town."
    assert wait_for(qapp, lambda: o.body.toPlainText() == "A quiet town.", 1)  # drawn on the next tick
    o.set_locked(True)
    assert not o.click_through and not (o.windowFlags() & Qt.WindowType.WindowTransparentForInput)
    o.finish(["https://warcraft.wiki.gg/wiki/Lakeshire"])
    assert "Lakeshire (warcraft.wiki.gg" in o.footer.text()
    assert not wait_for(qapp, lambda: not o.isVisible(), 0.6)  # locked: stays up
    o.set_locked(False)
    assert wait_for(qapp, lambda: not o.isVisible(), 3)        # lingers 0.2 s, then fades out
    assert o.click_through


def test_overlay_linger_zero_stays_up(qapp):
    from lorebook.ui.widgets import NarrativeOverlay

    o = NarrativeOverlay(linger_seconds=0)
    o.show_message("Lakeshire", "A quiet town.", note="1 of 3")
    assert "1 of 3" in o.footer.text()
    assert not wait_for(qapp, lambda: not o.isVisible(), 0.5)
    o.dismiss()
    assert wait_for(qapp, lambda: not o.isVisible(), 3)


def test_overlay_dark_panel(qapp):
    from lorebook.ui import theme
    from lorebook.ui.widgets import NarrativeOverlay

    title, body = theme.load_fonts()
    assert title == "Cinzel" and body == "Alegreya"  # bundled OFL fonts register
    o = NarrativeOverlay(linger_seconds=0)
    assert o.style_name == "dark" and o.icon.isVisibleTo(o)
    o.show_message("Lakeshire, Redridge Mountains", "A quiet town.", mode="location")
    assert (o.title.text(), o.subtitle.text(), o.icon.mode) == ("Lakeshire", "Redridge Mountains", "location")
    assert theme.GOLD in o.title.styleSheet()
    o.show_message("Marshal Marris", "Hm.", mode="npc")
    assert (o.title.text(), o.subtitle.text(), o.icon.mode) == ("Marshal Marris", "", "npc")
    o.recall_hint = "Ctrl+Alt+R to recall"
    o.begin("Lakeshire")
    assert o.hint.text() == "Ctrl+Alt+R to recall"
    o.grab()  # paints the dark panel and the icon without error
    o.dismiss()
    p = NarrativeOverlay(style="parchment")
    assert p.style_name == "parchment" and not p.icon.isVisibleTo(p)


def test_overlay_bottom_centre(qapp):
    from PyQt6.QtWidgets import QApplication
    from lorebook.ui.widgets import NarrativeOverlay

    o = NarrativeOverlay(linger_seconds=0)
    o.show_message("Lakeshire", "A quiet town.")
    geo = QApplication.primaryScreen().availableGeometry()
    assert abs((o.x() + o.width() // 2) - (geo.left() + geo.width() // 2)) <= 1
    assert o.y() + o.height() <= geo.bottom() - int(geo.height() * 0.13) + 1  # clears the action bars
    o.dismiss()


def test_pretty_key_and_mode_name():
    from lorebook.app import mode_name, pretty_key

    assert pretty_key("<ctrl>+<alt>+r") == "Ctrl+Alt+R"
    assert mode_name(Mode.LOCATION) == "location" and mode_name(Mode.IDLE) == ""


def test_journal_ago_and_paging(qapp):
    from lorebook.ui.widgets import Journal, ago

    assert (ago(10), ago(61), ago(150), ago(7300)) == ("just now", "1 minute ago", "2 minutes ago", "2 hours ago")
    j = Journal()
    entries = [{"title": f"Place {i}", "text": f"Text {i}.", "sources": [], "mode": "location", "facts": [],
                "at": 1000.0 - 60 * i} for i in range(3)]
    j.open_journal(entries, now=1000.0)
    assert j.list.item(2).text() == "Place 2\nPlace · 2 minutes ago"
    j.newer()  # already the newest: stays
    assert j.index == 0
    j.older(); j.older(); j.older()  # stops at the oldest
    assert j.index == 2 and j.body.toPlainText().startswith("Text 2.")
    j.grab()  # paints the cover without error
    j.close_journal()


def test_quest_panel(qapp):
    from lorebook.ui.widgets import QuestLogPanel

    p = QuestLogPanel()
    p.set_quests([{"title": "Blackrock Menace", "level": 21, "objectives": ["Obtain Battleworn Axe"],
                   "near": "quest giver"}])
    text = p.body.toPlainText()
    assert "Blackrock Menace" in text and "Obtain Battleworn Axe" in text and "Near you: quest giver" in text
    p.toggle()
    assert p.isVisible()
    p.toggle()
    assert not p.isVisible()


def _controller(db_path, tmp_path, url, **kw):
    from lorebook.app import Controller

    cfg = cfgmod.Config(db_path=str(db_path), bio_path=str(tmp_path / "bio.md"),
                        tidbits_seen_path=str(tmp_path / "seen.json"))
    cfg.text.url = cfg.vision.url = url
    return Controller(cfg, LoreDB(db_path), ask_npc_line=False, **kw)


def test_controller_location_end_to_end(qapp, db_path, tmp_path):
    with MockLLM("Red roofs and a calm lake.") as m:
        ctl = _controller(db_path, tmp_path, m.url)
        got = []
        ctl.narration_finished.connect(got.append)
        ctl.on_trigger(Mode.LOCATION, LAKESHIRE, None)
        assert wait_for(qapp, lambda: got)
        assert got == ["Red roofs and a calm lake."]
        assert ctl.overlay.body.toPlainText() == "Red roofs and a calm lake."
        assert "Blackrock Menace" in ctl.quest_panel.body.toPlainText()
        assert "Lakeshire" in m.requests[0]["messages"][1]["content"]


def test_controller_npc_history_and_inspect(qapp, db_path, tmp_path):
    with MockLLM("Well met.") as m:
        ctl = _controller(db_path, tmp_path, m.url)
        got = []
        ctl.narration_finished.connect(got.append)
        npc_state = replace(LAKESHIRE, mode=Mode.NPC, npc_id=382)
        ctl.on_trigger(Mode.NPC, npc_state, None)
        assert wait_for(qapp, lambda: got)
        ctl.npc_say(npc_state, "What news?")
        assert wait_for(qapp, lambda: len(got) == 2)
        assert ctl.npc_history[382] == [("(greets them)", "Well met."), ("What news?", "Well met.")]
        assert "Player: (greets them)\nYou: Well met." in m.requests[1]["messages"][1]["content"]
        shot = np.zeros((1080, 1920, 3), np.uint8)
        ctl.on_trigger(Mode.INSPECT, replace(LAKESHIRE, mode=Mode.INSPECT, cursor_x=0.5, cursor_y=0.5), shot)
        assert wait_for(qapp, lambda: len(got) == 3)
        assert len(m.requests[2]["messages"][1]["content"]) == 3


def test_controller_reports_unreachable_model(qapp, db_path, tmp_path):
    ctl = _controller(db_path, tmp_path, "http://127.0.0.1:9")
    ctl.cfg.text.timeout = 2
    got = []
    ctl.narration_finished.connect(got.append)
    ctl.on_trigger(Mode.LOCATION, LAKESHIRE, None)
    assert wait_for(qapp, lambda: got)
    # model down: the picked facts, plainly
    assert ctl.overlay.body.toPlainText().startswith("• A lakeside town of the test.")
    assert "The narrator is silent" in ctl.overlay.footer.text()
    assert ctl.history[0]["text"].startswith("• A lakeside town")


def test_controller_keeps_prompt_budget_under_old_config(qapp, db_path, tmp_path):
    with MockLLM("Red roofs and a calm lake.") as m:
        ctl = _controller(db_path, tmp_path, m.url)
        ctl.cfg.text.max_tokens = 400  # written by an older --write-config
        got = []
        ctl.narration_finished.connect(got.append)
        ctl.on_trigger(Mode.LOCATION, LAKESHIRE, None)
        assert wait_for(qapp, lambda: got)
        assert m.requests[-1]["max_tokens"] == 100


def test_controller_shows_facts_when_model_thinks(qapp, db_path, tmp_path):
    with MockLLM("Red roofs.", thinking=50, delay=0.05, honor_kwargs=False) as m:
        ctl = _controller(db_path, tmp_path, m.url)
        got = []
        ctl.narration_finished.connect(got.append)
        ctl.on_trigger(Mode.LOCATION, LAKESHIRE, None)
        assert wait_for(qapp, lambda: got)
        assert ctl.overlay.body.toPlainText().startswith("• A lakeside town of the test.")
        assert "The narrator is silent" in ctl.overlay.footer.text()


def test_controller_caches_by_prompt(qapp, db_path, tmp_path):
    with MockLLM("Red roofs and a calm lake.") as m:
        ctl = _controller(db_path, tmp_path, m.url)
        got = []
        ctl.narration_finished.connect(got.append)
        ctl.on_trigger(Mode.LOCATION, LAKESHIRE, None)
        assert wait_for(qapp, lambda: got)
        ctl.on_trigger(Mode.LOCATION, replace(LAKESHIRE, counter=2), None)
        assert wait_for(qapp, lambda: len(got) == 2)
        assert len(m.requests) == 1 and got[1] == "Red roofs and a calm lake."
        assert m.requests[0]["max_tokens"] == 100


def test_controller_trims_cut_off_reply(qapp, db_path, tmp_path):
    with MockLLM("The lake is calm and the town is quiet tonight. Smoke rises beyond") as m:
        ctl = _controller(db_path, tmp_path, m.url)
        got = []
        ctl.narration_finished.connect(got.append)
        ctl.on_trigger(Mode.LOCATION, LAKESHIRE, None)
        assert wait_for(qapp, lambda: got)
        want = "The lake is calm and the town is quiet tonight."
        assert got == [want] and ctl.overlay.body.toPlainText() == want


def test_controller_prewarms_new_subzone(qapp, db_path, tmp_path):
    with MockLLM("A quiet town.", delay=0.01) as m:
        ctl = _controller(db_path, tmp_path, m.url)
        got = []
        ctl.narration_finished.connect(got.append)
        ctl.on_state(LAKESHIRE)  # entering the subzone narrates it in the background
        assert wait_for(qapp, lambda: ctl.cache)
        assert not ctl.overlay.isVisible() and not got
        ctl.on_state(LAKESHIRE)  # same subzone: no second pre-warm
        ctl.on_trigger(Mode.LOCATION, LAKESHIRE, None)
        assert wait_for(qapp, lambda: got)
        assert got == ["A quiet town."] and len(m.requests) == 1


def test_controller_adopts_running_prewarm(qapp, db_path, tmp_path):
    with MockLLM("A quiet town by the lake.", delay=0.1) as m:
        ctl = _controller(db_path, tmp_path, m.url)
        got = []
        ctl.narration_finished.connect(got.append)
        ctl.on_state(LAKESHIRE)
        assert wait_for(qapp, lambda: ctl._prewarm_buf)
        ctl.on_trigger(Mode.LOCATION, LAKESHIRE, None)
        assert wait_for(qapp, lambda: got)
        assert got == ["A quiet town by the lake."] and len(m.requests) == 1
        assert ctl.overlay.body.toPlainText() == "A quiet town by the lake."


def test_controller_shows_facts_while_model_is_slow(qapp, db_path, tmp_path):
    with MockLLM("Late words.", first_delay=1.0) as m:
        ctl = _controller(db_path, tmp_path, m.url)
        ctl.cfg.fallback_seconds = 0.2
        got = []
        ctl.narration_finished.connect(got.append)
        ctl.on_trigger(Mode.LOCATION, LAKESHIRE, None)
        assert wait_for(qapp, lambda: "• A lakeside town" in ctl.overlay.body.toPlainText(), 0.9)
        assert wait_for(qapp, lambda: got)
        assert ctl.overlay.body.toPlainText() == "Late words."


def test_controller_recall_opens_journal(qapp, db_path, tmp_path):
    with MockLLM("Well met.") as m:
        ctl = _controller(db_path, tmp_path, m.url)
        ctl.recall()
        assert ctl.journal.isVisible() and "Nothing narrated yet" in ctl.journal.body.toPlainText()
        ctl.recall()  # the recall key closes it again
        assert not ctl.journal.isVisible()
        got = []
        ctl.narration_finished.connect(got.append)
        ctl.on_trigger(Mode.LOCATION, LAKESHIRE, None)
        assert wait_for(qapp, lambda: got)
        ctl.npc_say(replace(LAKESHIRE, mode=Mode.NPC, npc_id=382), "Hi")
        assert wait_for(qapp, lambda: len(got) == 2)
        ctl.recall()  # newest first
        j = ctl.journal
        assert j.title.text() == "Marshal Marris" and j.count.text() == "1 of 2" and j.list.count() == 2
        assert "Conversation" in j.list.item(0).text()
        j.older()
        assert (j.title.text(), j.subtitle.text()) == ("Lakeshire", "Redridge Mountains")
        assert j.count.text() == "2 of 2" and not j.older_btn.isEnabled() and j.newer_btn.isEnabled()
        page = j.body.toPlainText()
        assert "Drawn from" in page and "Fact L1." in page and "Sources: Lakeshire, Redridge" in page
        assert "example.test/Lakeshire" in j.body.toHtml()  # the page names link to the wiki
        j.newer()
        assert "The player is on" not in j.body.toPlainText()  # the prompt's notes on quests stay out
        j.list.setCurrentRow(0)  # clicking an entry shows it
        assert j.title.text() == "Marshal Marris"
        j.close_journal()
        assert not j.isVisible()


def test_controller_hidden_target_message(qapp, db_path, tmp_path):
    ctl = _controller(db_path, tmp_path, "http://127.0.0.1:9")
    ctl.on_trigger(Mode.NPC, replace(LAKESHIRE, mode=Mode.NPC, flags=Flag.TARGET_HIDDEN), None)
    assert "cannot make out" in ctl.overlay.body.toPlainText()


def test_reader_thread_emits_triggers_with_screenshot(qapp):
    from lorebook.app import ReaderThread, TriggerDetector

    frames = [LAKESHIRE, None, replace(LAKESHIRE, counter=2, mode=Mode.INSPECT)] + [replace(LAKESHIRE, counter=2, mode=Mode.INSPECT)] * 50

    class FakeReader:
        last_error = "no strip"

        def __init__(self):
            self.i = 0

        def read(self):
            f = frames[min(self.i, len(frames) - 1)]
            self.i += 1
            return f

        def screenshot(self):
            return np.ones((10, 10, 3), np.uint8)

    t = ReaderThread(FakeReader, 200, TriggerDetector())
    triggers, states, statuses = [], [], []
    t.trigger.connect(lambda m, s, shot: triggers.append((m, shot.shape)))
    t.state.connect(states.append)
    t.status.connect(statuses.append)
    t.start()
    assert wait_for(qapp, lambda: triggers)
    t.stop()
    t.wait(2000)
    assert triggers == [(Mode.INSPECT, (10, 10, 3))]
    assert len(states) == 2 and any("waiting" in s for s in statuses)
