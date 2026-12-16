"""WoW Lorebook companion: reads the addon's pixel strip, builds prompts from the lore database and
streams the local model's answer into a click-through parchment overlay.

    python -m lorebook.app                     # run (tray icon + overlays)
    python -m lorebook.app --check             # check the database and llama.cpp endpoints, then exit
    python -m lorebook.app --demo location     # no game needed: narrate Lakeshire once (also: npc, inspect)
    python -m lorebook.app --write-config      # write ~/.wow-lorebook/config.toml with defaults
"""
from __future__ import annotations

import argparse
import sys
import threading
import time
from dataclasses import replace
from pathlib import Path
from typing import Callable

import numpy as np
from PyQt6.QtCore import QObject, QThread, pyqtSignal
from PyQt6.QtGui import QAction, QColor, QIcon, QPainter, QPixmap
from PyQt6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from . import bio as biomod
from . import config as cfgmod
from .capture import inspect_crops
from .context import ContextBuilder, Prompt, resolve_place
from .db import LoreDB
from .llm import ChatClient, LLMError
from .protocol import GameState, Mode, crc32


# ---------------------------------------------------------------------------------------------
# Trigger edges
# ---------------------------------------------------------------------------------------------
class TriggerDetector:
    """Emits a mode when the strip's (counter, mode) pair changes. The first frame seen only primes
    the detector, so starting the companion mid-session doesn't replay the last command."""

    def __init__(self, location_cooldown: float = 90.0, clock: Callable[[], float] = time.monotonic):
        self.last: GameState | None = None
        self.cooldown = location_cooldown
        self.clock = clock
        self._last_loc_time = -1e9
        self._last_loc_subzone: int | None = None

    def feed(self, state: GameState) -> Mode | None:
        prev, self.last = self.last, state
        if prev is None or state.same_trigger(prev) or state.mode == Mode.IDLE:
            return None
        if state.mode == Mode.LOCATION:
            now = self.clock()
            # Asking again in the same place is a deliberate /lore loc; a new subzone inside the
            # cooldown is the addon's automatic trigger, which we throttle.
            if state.subzone_hash != self._last_loc_subzone and now - self._last_loc_time < self.cooldown:
                self._last_loc_subzone = state.subzone_hash
                return None
            self._last_loc_time, self._last_loc_subzone = now, state.subzone_hash
        return state.mode


# ---------------------------------------------------------------------------------------------
# Threads
# ---------------------------------------------------------------------------------------------
class ReaderThread(QThread):
    state = pyqtSignal(object)                   # GameState
    trigger = pyqtSignal(object, object, object)  # Mode, GameState, screenshot (np.ndarray | None)
    status = pyqtSignal(str)

    def __init__(self, reader_factory: Callable[[], object], hz: float, detector: TriggerDetector):
        super().__init__()
        self.reader_factory = reader_factory
        self.period = 1.0 / max(hz, 1.0)
        self.detector = detector
        self._stop = threading.Event()

    def stop(self) -> None:
        self._stop.set()

    def run(self) -> None:
        try:
            reader = self.reader_factory()
        except Exception as exc:
            self.status.emit(f"screen capture unavailable: {exc}")
            return
        last_state, last_err = None, None
        while not self._stop.is_set():
            t0 = time.monotonic()
            st = reader.read()
            if st is None:
                err = getattr(reader, "last_error", "no strip")
                if err != last_err:
                    self.status.emit(f"waiting for the addon strip ({err})")
                    last_err = err
            else:
                if last_err is not None:
                    self.status.emit("strip found")
                    last_err = None
                mode = self.detector.feed(st)
                if mode is not None:
                    shot = reader.screenshot() if mode == Mode.INSPECT else None
                    self.trigger.emit(mode, st, shot)
                if st != last_state:
                    self.state.emit(st)
                    last_state = st
            self._stop.wait(max(0.0, self.period - (time.monotonic() - t0)))


class LLMWorker(QThread):
    token = pyqtSignal(str)
    done = pyqtSignal(str)
    failed = pyqtSignal(str)

    def __init__(self, client: ChatClient, messages: list[dict]):
        super().__init__()
        self.client = client
        self.messages = messages
        self._cancel = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    def run(self) -> None:
        out = []
        try:
            for tok in self.client.stream(self.messages, cancelled=self._cancel.is_set):
                if self._cancel.is_set():
                    break
                out.append(tok)
                self.token.emit(tok)
        except LLMError as exc:
            self.failed.emit(str(exc))
            return
        except Exception as exc:  # keep the app alive on unexpected errors
            self.failed.emit(f"{exc.__class__.__name__}: {exc}")
            return
        self.done.emit("".join(out))


# ---------------------------------------------------------------------------------------------
# Controller
# ---------------------------------------------------------------------------------------------
class Controller(QObject):
    status = pyqtSignal(str)
    narration_finished = pyqtSignal(str)

    def __init__(self, cfg: cfgmod.Config, db: LoreDB, text_client: ChatClient | None = None,
                 vision_client: ChatClient | None = None, ask_npc_line: bool = True):
        super().__init__()
        from .ui.widgets import NarrativeOverlay, QuestLogPanel

        self.cfg = cfg
        self.db = db
        self.bio_text = biomod.ensure(cfg.bio_path)
        self.text = text_client or ChatClient(cfg.text)
        self.vision = vision_client or ChatClient(cfg.vision)
        self.ask_npc_line = ask_npc_line
        self.overlay = NarrativeOverlay(cfg.overlay_width, cfg.overlay_anchor, cfg.font_size, cfg.narrative_seconds)
        anchor = cfg.overlay_anchor.replace("bottom", "top")
        self.quest_panel = QuestLogPanel("topleft" if anchor == "topright" else "topright", cfg.font_size - 1)
        self.worker: LLMWorker | None = None
        self._npc_prompt = None
        self._bio_editor = None
        self.state: GameState | None = None
        self.npc_history: dict[int, list[tuple[str, str]]] = {}
        self._pending_npc: tuple[int, str] | None = None

    def builder(self) -> ContextBuilder:
        return ContextBuilder(self.db, self.bio_text, self.cfg.location_radius)

    # ---- state ------------------------------------------------------------------------------
    def on_state(self, state: GameState) -> None:
        self.state = state
        self.quest_panel.set_quests(self.quest_rows(state))

    def quest_rows(self, state: GameState) -> list[dict]:
        place = resolve_place(self.db, state)
        near = {}
        if state.player_x is not None and place.zone_area is not None:
            for q, label, _ in self.db.quests_near(state.quests, place.zone_area, state.player_x * 100,
                                                   state.player_y * 100, self.cfg.location_radius):
                near[q["quest_id"]] = label
        rows = []
        known = {q["quest_id"]: q for q in self.db.quests(state.quests)}
        for qid in state.quests:
            q = known.get(qid)
            if q is None:
                rows.append({"title": f"Quest {qid}", "objectives": [], "near": None})
                continue
            objs = [o.strip() for o in (q["objectives"] or "").splitlines() if o.strip()]
            rows.append({"title": q["title"], "level": q["quest_level"], "objectives": objs, "near": near.get(qid)})
        return rows

    # ---- triggers ---------------------------------------------------------------------------
    def on_trigger(self, mode: Mode, state: GameState, shot: np.ndarray | None) -> None:
        self.on_state(state)
        b = self.builder()
        if mode == Mode.LOCATION:
            self.run_prompt(b.location(state))
        elif mode == Mode.INSPECT:
            if shot is None:
                self.overlay.show_message("Inspect", "No screenshot was available.")
                return
            tight, wide = inspect_crops(shot, state)
            if self.cfg.save_screenshots:
                self._save_crops(tight, wide)
            self.run_prompt(b.inspect(state, tight, wide))
        elif mode == Mode.NPC:
            probe = b.npc(state)
            if probe.note:
                self.overlay.show_message(probe.title, probe.note)
                return
            if self.ask_npc_line:
                self._ask_line(state, probe.title)
            else:
                self.npc_say(state, "")

    def _ask_line(self, state: GameState, name: str) -> None:
        from .ui.widgets import NpcPrompt

        dlg = NpcPrompt(name)
        dlg.said.connect(lambda text, st=state: self.npc_say(st, text))
        self._npc_prompt = dlg
        dlg.open_centered()

    def npc_say(self, state: GameState, line: str) -> None:
        hist = self.npc_history.get(state.npc_id, [])
        prompt = self.builder().npc(state, line, hist)
        self._pending_npc = (state.npc_id, line.strip() or "(greets them)")
        self.run_prompt(prompt)

    def run_prompt(self, prompt: Prompt) -> None:
        if prompt.note:
            self.overlay.show_message(prompt.title, prompt.note)
            return
        if prompt.mode != Mode.NPC:
            self._pending_npc = None
        self.cancel()
        client = self.vision if prompt.vision else self.text
        self.overlay.begin(prompt.title)
        w = LLMWorker(client, prompt.messages)
        w.token.connect(self.overlay.append)
        w.done.connect(lambda text, p=prompt, wk=w: self._done(wk, p, text))
        w.failed.connect(lambda err, wk=w: self._failed(wk, err))
        self.worker = w
        w.start()

    def _done(self, worker: LLMWorker, prompt: Prompt, text: str) -> None:
        if worker is not self.worker:
            return
        self.overlay.finish(prompt.sources)
        if self._pending_npc and prompt.mode == Mode.NPC:
            npc_id, line = self._pending_npc
            self.npc_history.setdefault(npc_id, []).append((line, text.strip()))
            del self.npc_history[npc_id][:-6]
            self._pending_npc = None
        self.narration_finished.emit(text)

    def _failed(self, worker: LLMWorker, err: str) -> None:
        if worker is not self.worker:
            return
        self.overlay.append(("\n\n" if self.overlay.text else "") + f"[The narrator is silent: {err}]")
        self.overlay.finish()
        self.status.emit(err)
        self.narration_finished.emit("")

    def cancel(self) -> None:
        if self.worker is not None:
            self.worker.cancel()
            self.worker = None

    def _save_crops(self, tight: np.ndarray, wide: np.ndarray) -> None:
        from PIL import Image

        out = Path(self.cfg.bio_path).parent / "inspect"
        out.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        Image.fromarray(tight).save(out / f"{stamp}-tight.png")
        Image.fromarray(wide).save(out / f"{stamp}-wide.png")

    # ---- user actions -----------------------------------------------------------------------
    def toggle_lock(self) -> None:
        self.overlay.toggle_lock()

    def dismiss(self) -> None:
        self.cancel()
        self.overlay.dismiss()

    def edit_bio(self) -> None:
        from .ui.widgets import BioEditor

        dlg = BioEditor(biomod.load(self.cfg.bio_path) or biomod.TEMPLATE)
        dlg.saved.connect(self._save_bio)
        self._bio_editor = dlg
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()

    def _save_bio(self, text: str) -> None:
        biomod.save(self.cfg.bio_path, text)
        self.bio_text = text
        self.status.emit("bio saved")


# ---------------------------------------------------------------------------------------------
# Demo states (no game needed)
# ---------------------------------------------------------------------------------------------
def demo_state(kind: str) -> tuple[Mode, GameState, np.ndarray | None]:
    base = GameState(counter=1, ui_map_id=1433, player_x=0.29, player_y=0.47,
                     subzone_hash=crc32("Lakeshire"), quests=(20, 19, 97279))
    if kind == "location":
        return Mode.LOCATION, replace(base, mode=Mode.LOCATION), None
    if kind == "npc":
        return Mode.NPC, replace(base, mode=Mode.NPC, npc_id=344), None
    if kind == "inspect":
        img = np.zeros((1080, 1920, 3), np.uint8)
        img[:, :] = (60, 90, 140)
        img[700:, :] = (70, 110, 60)
        img[480:700, 860:1060] = (150, 60, 40)  # a red-roofed building, roughly
        return Mode.INSPECT, replace(base, mode=Mode.INSPECT, cursor_x=0.5, cursor_y=0.55), img
    raise ValueError(f"unknown demo: {kind}")


def check(cfg: cfgmod.Config) -> int:
    ok = True
    try:
        db = LoreDB(cfg.db_path)
        print(f"database: {cfg.db_path}\n  {db.stats()}")
    except Exception as exc:
        print(f"database: FAILED ({exc})")
        ok = False
    for name, ep in (("text", cfg.text), ("vision", cfg.vision)):
        c = ChatClient(ep)
        healthy = c.health()
        print(f"{name} model: {ep.url} -> {'ok' if healthy else 'not reachable'}")
        if healthy:
            try:
                reply = c.complete([{"role": "user", "content": "Reply with the single word: ready"}], max_tokens=8)
                print(f"  reply: {reply.strip()[:60]!r}")
            except LLMError as exc:
                print(f"  chat failed: {exc}")
                ok = False
        else:
            ok = False
    print(f"bio: {cfg.bio_path} ({'exists' if Path(cfg.bio_path).exists() else 'will be created'})")
    return 0 if ok else 1


def make_icon() -> QIcon:
    pm = QPixmap(32, 32)
    pm.fill(QColor(0, 0, 0, 0))
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setBrush(QColor(226, 204, 156))
    p.setPen(QColor(110, 78, 38))
    p.drawRoundedRect(4, 3, 24, 26, 3, 3)
    p.drawLine(16, 6, 16, 26)
    p.end()
    return QIcon(pm)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", help="path to config.toml (default ~/.wow-lorebook/config.toml)")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--demo", choices=["location", "npc", "inspect"])
    ap.add_argument("--say", default="", help="with --demo npc: what the player says")
    ap.add_argument("--write-config", action="store_true")
    args = ap.parse_args(argv)

    cfg = cfgmod.load(args.config)
    if args.write_config:
        path = Path(args.config) if args.config else cfgmod.HOME / "config.toml"
        if path.exists():
            print(f"{path} already exists; not overwriting")
            return 1
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(cfgmod.dumps(cfg), encoding="utf-8")
        print(f"wrote {path}")
        return 0
    if args.check:
        return check(cfg)

    app = QApplication(sys.argv[:1])
    app.setQuitOnLastWindowClosed(False)
    db = LoreDB(cfg.db_path)
    ctl = Controller(cfg, db, ask_npc_line=args.demo is None)
    ctl.status.connect(lambda m: print(f"[lorebook] {m}"))

    if args.demo:
        mode, state, shot = demo_state(args.demo)
        ctl.overlay.linger_ms = 4000
        ctl.narration_finished.connect(lambda text: print(text or "(no text)"))
        ctl.overlay.dismissed.connect(app.quit)
        if mode == Mode.NPC:
            ctl.on_state(state)
            ctl.npc_say(state, args.say)
        else:
            ctl.on_trigger(mode, state, shot)
        return app.exec()

    from .capture import ScreenReader
    from .hotkeys import Hotkeys

    detector = TriggerDetector(cfg.auto_location_cooldown)
    reader = ReaderThread(lambda: ScreenReader(cfg.corner, cfg.monitor), cfg.poll_hz, detector)
    reader.state.connect(ctl.on_state)
    reader.trigger.connect(ctl.on_trigger)
    reader.status.connect(lambda m: print(f"[lorebook] {m}"))

    class Bridge(QObject):  # pynput calls back on its own thread; queue onto the GUI thread
        lock = pyqtSignal()
        dismiss = pyqtSignal()
        quests = pyqtSignal()
        bio = pyqtSignal()

    bridge = Bridge()
    bridge.lock.connect(ctl.toggle_lock)
    bridge.dismiss.connect(ctl.dismiss)
    bridge.quests.connect(ctl.quest_panel.toggle)
    bridge.bio.connect(ctl.edit_bio)
    keys = Hotkeys({cfg.hotkey_lock: bridge.lock.emit, cfg.hotkey_dismiss: bridge.dismiss.emit,
                    cfg.hotkey_quests: bridge.quests.emit, cfg.hotkey_bio: bridge.bio.emit})
    if keys.start():
        print(f"[lorebook] hotkeys: lock {cfg.hotkey_lock}, dismiss {cfg.hotkey_dismiss}, "
              f"quests {cfg.hotkey_quests}, bio {cfg.hotkey_bio}")
    else:
        print(f"[lorebook] {keys.error}; use the tray menu")

    tray = None
    if QSystemTrayIcon.isSystemTrayAvailable():
        tray = QSystemTrayIcon(make_icon())
        menu = QMenu()
        for label, fn in (("Quest log", ctl.quest_panel.toggle), ("Edit bio…", ctl.edit_bio),
                          ("Lock / unlock narration", ctl.toggle_lock), ("Dismiss narration", ctl.dismiss)):
            act = QAction(label, menu)
            act.triggered.connect(fn)
            menu.addAction(act)
        menu.addSeparator()
        quit_act = QAction("Quit", menu)
        quit_act.triggered.connect(app.quit)
        menu.addAction(quit_act)
        tray.setContextMenu(menu)
        tray.setToolTip("WoW Lorebook")
        tray.show()
        tray._menu = menu  # keep a reference

    def shutdown() -> None:
        keys.stop()
        reader.stop()
        reader.wait(2000)
        ctl.cancel()

    app.aboutToQuit.connect(shutdown)
    reader.start()
    print(f"[lorebook] reading the {cfg.corner} corner of monitor {cfg.monitor}; database {cfg.db_path}")
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
