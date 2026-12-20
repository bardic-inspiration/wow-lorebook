"""WoW Lorebook companion: reads the addon's signal, picks lore from the library in the database and
shows it in a click-through overlay. The local model only names what Inspect points at.

    python -m lorebook.app                     # run (tray icon + overlays)
    python -m lorebook.app --check             # check the database and llama.cpp endpoints, then exit
    python -m lorebook.app --demo location     # no game needed: Nesingwary's Expedition (also: npc, inspect, look)
    python -m lorebook.app --demo location --once   # ... and quit when the narration fades
    python -m lorebook.app --write-config      # write ~/.wow-lorebook/config.toml with defaults
"""
from __future__ import annotations

import argparse
import sys
import signal
import threading
import time
from collections import deque
from pathlib import Path
from typing import Callable

import numpy as np
from PyQt6.QtCore import QObject, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import QAction, QColor, QIcon, QPainter, QPixmap
from PyQt6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from . import bio as biomod
from . import config as cfgmod
from . import inspectq
from .capture import inspect_crops
from .context import Narration, Narrator, resolve_place
from .db import LoreDB
from .demo import demo_state
from .library import Library, Query
from .llm import ChatClient, LLMError
from .tidbitpick import SeenList
from .protocol import GameState, Mode
from .ui import theme


# ---------------------------------------------------------------------------------------------
# Trigger edges
# ---------------------------------------------------------------------------------------------

def mode_name(mode: Mode) -> str:
    """'location' | 'npc' | 'inspect' for the overlay's icon; '' for anything else."""
    return {Mode.LOCATION: "location", Mode.NPC: "npc", Mode.INSPECT: "inspect"}.get(mode, "")


def pretty_key(spec: str) -> str:
    """'<ctrl>+<alt>+r' -> 'Ctrl+Alt+R'."""
    return "+".join(p.strip("<>").capitalize() if len(p.strip("<>")) > 1 else p.upper() for p in spec.split("+"))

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
    """One model call off the GUI thread. Today only the inspect query uses it."""
    token = pyqtSignal(str)
    done = pyqtSignal(str)
    failed = pyqtSignal(str)

    def __init__(self, client: ChatClient, messages: list[dict], max_tokens: int | None = None, **overrides):
        super().__init__()
        self.client = client
        self.messages = messages
        self.max_tokens = max_tokens
        self.overrides = overrides
        self._cancel = threading.Event()
        self.result: str | None = None  # set before done/failed is emitted
        self.error: str | None = None

    def cancel(self) -> None:
        self._cancel.set()

    def run(self) -> None:
        out = []
        try:
            for tok in self.client.stream(self.messages, cancelled=self._cancel.is_set,
                                          max_tokens=self.max_tokens, **self.overrides):
                if self._cancel.is_set():
                    break
                out.append(tok)
                self.token.emit(tok)
        except LLMError as exc:
            self.error = str(exc)
            self.failed.emit(self.error)
            return
        except Exception as exc:  # keep the app alive on unexpected errors
            self.error = f"{exc.__class__.__name__}: {exc}"
            self.failed.emit(self.error)
            return
        self.result = "".join(out)
        self.done.emit(self.result)


# ---------------------------------------------------------------------------------------------
# Controller
# ---------------------------------------------------------------------------------------------
class Controller(QObject):
    """Turns triggers into narrations. Location and NPC come straight from the lore library; Inspect
    asks the model what the cursor is on only when the game didn't say (lorebook.inspectq)."""
    status = pyqtSignal(str)
    narration_finished = pyqtSignal(str)

    def __init__(self, cfg: cfgmod.Config, db: LoreDB, text_client: ChatClient | None = None,
                 vision_client: ChatClient | None = None):
        super().__init__()
        from .ui.widgets import Journal, NarrativeOverlay, QuestLogPanel

        self.cfg = cfg
        self.db = db
        self.text = text_client or ChatClient(cfg.text)
        self.vision = vision_client or ChatClient(cfg.vision)
        theme.load_fonts(cfg.font_title, cfg.font_body)
        self.overlay = NarrativeOverlay(cfg.overlay_width, cfg.overlay_anchor, cfg.font_size, cfg.narrative_seconds,
                                        cfg.overlay_style, cfg.overlay_margin)
        anchor = cfg.overlay_anchor.replace("bottom", "top")
        self.quest_panel = QuestLogPanel("topleft" if anchor == "topright" else "topright", cfg.font_size - 1)
        self.journal = Journal(cfg.font_size - 1)
        self._bio_editor = None
        self.state: GameState | None = None
        self.history: deque[dict] = deque(maxlen=max(1, cfg.history_size))
        self.seen = SeenList(cfg.tidbits_seen_path or None, cfg.tidbit_memory)
        self.library = Library.from_conn(db.conn)
        self.narrator = Narrator(db, self.library, self.seen, cfg.location_radius)
        # The inspect query under way: its worker, and what to answer with when it ends.
        self.worker: LLMWorker | None = None
        self._pending: tuple[GameState, str, list] | None = None
        self._timeout = QTimer(self, singleShot=True)
        self._timeout.timeout.connect(self._inspect_timed_out)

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
        if mode == Mode.LOCATION:
            self.show(self.narrator.location(state))
        elif mode == Mode.NPC:
            self.show(self.narrator.npc(state))
        elif mode == Mode.INSPECT:
            self.inspect(state, shot)

    def show(self, n: Narration) -> None:
        """Put a narration on screen at once, keep it for the journal and mark its snippets seen."""
        self.cancel()
        self.overlay.show_message(n.title, n.text, n.sources, note=n.note, mode=mode_name(n.mode))
        self.history.appendleft({"title": n.title, "text": n.text, "sources": list(n.sources),
                                 "mode": mode_name(n.mode), "facts": list(n.facts), "at": time.time()})
        for sid in n.shown:
            self.seen.mark(sid)
        self.narration_finished.emit(n.text)

    def inspect(self, state: GameState, shot: np.ndarray | None) -> None:
        place, entity, name = self.narrator.inspect_target(state)
        if entity is not None:
            self.show(self.narrator.inspect(state, Query(entity.id), name))
            return
        if not self.library.has_zone(place.zone_area):
            self.show(self.narrator.inspect(state, Query(), name))
            return
        candidates = self.library.candidates(place)
        tight = wide = None
        if not name:
            if shot is None:
                self.show(self.narrator.inspect(state, Query(), note="No screenshot was available."))
                return
            tight, wide = inspect_crops(shot, state)
            if self.cfg.save_screenshots:
                self._save_crops(tight, wide)
        msgs = inspectq.messages(place.label, name, candidates, tight, wide)
        self.cancel()
        self.overlay.begin(f"Looking closer: {name}" if name else "Looking closer…", mode="inspect")
        w = LLMWorker(self.text if name else self.vision, msgs, inspectq.REPLY_TOKENS,
                      response_format=inspectq.response_format(candidates), temperature=0.1)
        w.done.connect(lambda text, wk=w: self._inspect_done(wk, text))
        w.failed.connect(lambda err, wk=w: self._inspect_failed(wk, err))
        self.worker, self._pending = w, (state, name, candidates)
        if self.cfg.inspect_timeout > 0:
            self._timeout.start(int(self.cfg.inspect_timeout * 1000))
        w.start()

    def _inspect_done(self, worker: LLMWorker, text: str) -> None:
        if worker is not self.worker or self._pending is None:
            return
        state, name, candidates = self._pending
        self.worker, self._pending = None, None
        self._timeout.stop()
        self.show(self.narrator.inspect(state, inspectq.parse(text, candidates), name))

    def _inspect_failed(self, worker: LLMWorker, err: str) -> None:
        if worker is not self.worker or self._pending is None:
            return
        self.status.emit(err)
        self._give_up("The narrator couldn't make it out.")

    def _inspect_timed_out(self) -> None:
        if self.worker is not None:
            self.status.emit(f"the inspect query took longer than {self.cfg.inspect_timeout:g} s")
            self._give_up("The narrator was too slow to tell.")

    def _give_up(self, note: str) -> None:
        state, name, _ = self._pending or (self.state or GameState(), "", [])
        self.show(self.narrator.inspect(state, Query(), name, note=note))

    def cancel(self) -> None:
        self._timeout.stop()
        if self.worker is not None:
            self.worker.cancel()
            self.worker = None
        self._pending = None

    def _save_crops(self, tight: np.ndarray, wide: np.ndarray) -> None:
        from PIL import Image

        out = Path(self.cfg.bio_path).parent / "inspect"
        out.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        Image.fromarray(tight).save(out / f"{stamp}-tight.png")
        Image.fromarray(wide).save(out / f"{stamp}-wide.png")

    # ---- user actions -----------------------------------------------------------------------
    def recall(self) -> None:
        """Open the journal on the newest narration, or close it if it is open."""
        if self.journal.isVisible():
            self.journal.close_journal()
        else:
            self.journal.open_journal(self.history)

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
        self.status.emit("bio saved")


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


def setup_controls(app: QApplication, ctl: Controller, cfg: cfgmod.Config):
    """Global hotkeys and the tray menu. Returns (hotkeys, tray) so the caller keeps references."""
    from .hotkeys import Hotkeys

    class Bridge(QObject):  # pynput calls back on its own thread; queue onto the GUI thread
        lock = pyqtSignal()
        dismiss = pyqtSignal()
        recall = pyqtSignal()
        quests = pyqtSignal()
        bio = pyqtSignal()

    bridge = Bridge(app)
    bridge.lock.connect(ctl.toggle_lock)
    bridge.dismiss.connect(ctl.dismiss)
    bridge.recall.connect(ctl.recall)
    bridge.quests.connect(ctl.quest_panel.toggle)
    bridge.bio.connect(ctl.edit_bio)
    keys = Hotkeys({cfg.hotkey_lock: bridge.lock.emit, cfg.hotkey_dismiss: bridge.dismiss.emit,
                    cfg.hotkey_recall: bridge.recall.emit, cfg.hotkey_quests: bridge.quests.emit,
                    cfg.hotkey_bio: bridge.bio.emit})
    if keys.start():
        ctl.overlay.recall_hint = f"{pretty_key(cfg.hotkey_recall)}: journal"
        print(f"[lorebook] hotkeys: recall {cfg.hotkey_recall}, lock {cfg.hotkey_lock}, dismiss {cfg.hotkey_dismiss}, "
              f"quests {cfg.hotkey_quests}, bio {cfg.hotkey_bio}")
    else:
        print(f"[lorebook] {keys.error}; use the tray menu")
    keys._bridge = bridge  # keep a reference

    tray = None
    if QSystemTrayIcon.isSystemTrayAvailable():
        tray = QSystemTrayIcon(make_icon())
        menu = QMenu()
        for label, fn in (("Lorebook journal", ctl.recall), ("Quest log", ctl.quest_panel.toggle),
                          ("Edit bio…", ctl.edit_bio), ("Lock / unlock narration", ctl.toggle_lock),
                          ("Dismiss narration", ctl.dismiss)):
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
    return keys, tray


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", help="path to config.toml (default ~/.wow-lorebook/config.toml)")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--demo", choices=["location", "npc", "inspect", "look"])
    ap.add_argument("--once", action="store_true", help="with --demo: quit when the narration is dismissed")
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
    # Ctrl+C in the terminal quits; the timer lets Python see the signal while Qt runs.
    signal.signal(signal.SIGINT, lambda *_: app.quit())
    tick = QTimer()
    tick.timeout.connect(lambda: None)
    tick.start(300)
    db = LoreDB(cfg.db_path)
    ctl = Controller(cfg, db)
    ctl.status.connect(lambda m: print(f"[lorebook] {m}"))
    keys, tray = setup_controls(app, ctl, cfg)
    app.aboutToQuit.connect(lambda: (keys.stop(), ctl.cancel()))

    if args.demo:
        mode, state, shot = demo_state(args.demo)
        ctl.narration_finished.connect(lambda text: print(text or "(no text)"))
        if args.once:
            ctl.overlay.dismissed.connect(app.quit)
        else:
            print(f"[lorebook] demo running: {cfg.hotkey_recall} or the tray opens the journal; Ctrl+C or tray Quit to stop")
        ctl.on_trigger(mode, state, shot)
        return app.exec()

    from .capture import ScreenReader
    from .screens import MonitorError, check_monitor

    try:
        check_monitor(cfg.monitor)
    except MonitorError as exc:
        print(f"[lorebook] {exc}")
        return 1
    except Exception:  # noqa: BLE001 - monitors can't be listed; the reader reports its own error
        pass
    detector = TriggerDetector(cfg.auto_location_cooldown)
    reader = ReaderThread(lambda: ScreenReader(cfg.corner, cfg.monitor), cfg.poll_hz, detector)
    reader.state.connect(ctl.on_state)
    reader.trigger.connect(ctl.on_trigger)
    reader.status.connect(lambda m: print(f"[lorebook] {m}"))

    def shutdown() -> None:
        reader.stop()
        reader.wait(2000)

    app.aboutToQuit.connect(shutdown)
    reader.start()
    print(f"[lorebook] reading the {cfg.corner} corner of monitor {cfg.monitor}; database {cfg.db_path}")
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
