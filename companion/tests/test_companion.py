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
    assert "A lakeside town." in text or "Lakeshire text." in text
    assert "Blackrock Menace" in text and "Wayward Weapons" in text
    assert "Nearby, on their path" in text and "Slay a Blackrock Outrunner" in text  # (60,50) spawn
    assert "Brannoc" in text
    assert p.sources == ["https://example.test/Lakeshire"]
    assert "Classic-era" in p.messages[0]["content"]


def test_npc_prompt_and_hidden_target(db_path):
    cb = ContextBuilder(LoreDB(db_path))
    st = replace(LAKESHIRE, mode=Mode.NPC, npc_id=382, quests=(20,))
    p = cb.npc(st, "Any news?", history=[("Hello", "Well met, citizen.")])
    text = p.messages[1]["content"]
    assert p.title == "Marshal Marris" and "Marris text." in text
    assert "Friendly to: Alliance" in text and "Level 25" in text
    assert 'on "Blackrock Menace", which they return to this NPC' in text
    assert 'can give "Wayward Weapons"' in text
    assert "Player: Hello\nMarshal Marris: Well met, citizen." in text
    assert text.endswith("The player says: Any news?")
    assert "Speak as the named character" in p.messages[0]["content"]
    hidden = cb.npc(replace(st, flags=Flag.TARGET_HIDDEN, npc_id=0))
    assert hidden.note and not hidden.messages
    assert cb.npc(replace(st, npc_id=999999)).note.startswith("This character is not")


def test_inspect_prompt_has_two_images(db_path):
    cb = ContextBuilder(LoreDB(db_path))
    img = np.zeros((300, 400, 3), np.uint8)
    p = cb.inspect(replace(LAKESHIRE, mode=Mode.INSPECT), img, img)
    content = p.messages[1]["content"]
    assert p.vision and [c["type"] for c in content] == ["text", "image_url", "image_url"]
    assert "Lakeshire" in content[0]["text"]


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
    assert o.body.toPlainText() == "A quiet town."
    o.set_locked(True)
    assert not o.click_through and not (o.windowFlags() & Qt.WindowType.WindowTransparentForInput)
    o.finish(["https://warcraft.wiki.gg/wiki/Lakeshire"])
    assert "Lakeshire (warcraft.wiki.gg" in o.footer.text()
    assert not wait_for(qapp, lambda: not o.isVisible(), 0.6)  # locked: stays up
    o.set_locked(False)
    assert wait_for(qapp, lambda: not o.isVisible(), 3)        # lingers 0.2 s, then fades out
    assert o.click_through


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

    cfg = cfgmod.Config(db_path=str(db_path), bio_path=str(tmp_path / "bio.md"))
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
        assert "Player: (greets them)\nMarshal Marris: Well met." in m.requests[1]["messages"][1]["content"]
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
    assert "The narrator is silent" in ctl.overlay.body.toPlainText()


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
