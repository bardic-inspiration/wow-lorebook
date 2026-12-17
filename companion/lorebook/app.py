"""WoW Lorebook companion: reads the addon's pixel strip, builds prompts from the lore database and
streams the local model's answer into a click-through parchment overlay.

    python -m lorebook.app                     # run (tray icon + overlays)
    python -m lorebook.app --check             # check the database and llama.cpp endpoints, then exit
    python -m lorebook.app --demo location     # no game needed: narrate Lakeshire (also: npc, inspect)
    python -m lorebook.app --demo location --once   # ... and quit when the narration fades
    python -m lorebook.app --write-config      # write ~/.wow-lorebook/config.toml with defaults
"""
from __future__ import annotations

import argparse
import sys
import signal
import threading
import time
from collections import OrderedDict, deque
from pathlib import Path
from typing import Callable

import numpy as np
from PyQt6.QtCore import QObject, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import QAction, QColor, QIcon, QPainter, QPixmap
from PyQt6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from . import bio as biomod
from . import config as cfgmod
from .capture import inspect_crops
from .context import ContextBuilder, Prompt, resolve_place
from .tidbitpick import SeenList
from .db import LoreDB
from .demo import demo_state
from .facts import tidy
from .llm import ChatClient, LLMError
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
    token = pyqtSignal(str)
    done = pyqtSignal(str)
    failed = pyqtSignal(str)

    def __init__(self, client: ChatClient, messages: list[dict], max_tokens: int | None = None):
        super().__init__()
        self.client = client
        self.messages = messages
        self.max_tokens = max_tokens
        self._cancel = threading.Event()
        self.result: str | None = None  # set before done/failed is emitted
        self.error: str | None = None

    def cancel(self) -> None:
        self._cancel.set()

    def run(self) -> None:
        out = []
        try:
            for tok in self.client.stream(self.messages, cancelled=self._cancel.is_set,
                                          max_tokens=self.max_tokens):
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
        theme.load_fonts(cfg.font_title, cfg.font_body)
        self.overlay = NarrativeOverlay(cfg.overlay_width, cfg.overlay_anchor, cfg.font_size, cfg.narrative_seconds,
                                        cfg.overlay_style, cfg.overlay_margin)
        anchor = cfg.overlay_anchor.replace("bottom", "top")
        self.quest_panel = QuestLogPanel("topleft" if anchor == "topright" else "topright", cfg.font_size - 1)
        self.worker: LLMWorker | None = None
        self._prompt: Prompt | None = None
        self._npc_prompt = None
        self._bio_editor = None
        self.state: GameState | None = None
        self.npc_history: dict[int, list[tuple[str, str]]] = {}
        self._pending_npc: tuple[int, str] | None = None
        # Narrations by prompt (see Prompt.cache_key), newest last, and past narrations for recall.
        self.cache: OrderedDict[str, str] = OrderedDict()
        self.history: deque[dict] = deque(maxlen=max(1, cfg.history_size))
        self._recall_index: int | None = None
        # Background narration of a newly entered subzone.
        self.prewarm_worker: LLMWorker | None = None
        self._prewarm_key = ""
        self._prewarm_buf: list[str] = []
        self._last_subzone: int | None = None
        self._fallback = QTimer(self, singleShot=True)
        self._fallback.timeout.connect(self._show_fallback)
        self._streamed = False
        self.tidbits_seen = SeenList(cfg.tidbits_seen_path or None, cfg.tidbit_memory)

    def builder(self) -> ContextBuilder:
        return ContextBuilder(self.db, self.bio_text, self.cfg.location_radius, self.tidbits_seen)

    # ---- state ------------------------------------------------------------------------------
    def on_state(self, state: GameState, prewarm: bool = True) -> None:
        self.state = state
        self.quest_panel.set_quests(self.quest_rows(state))
        if state.subzone_hash != self._last_subzone:
            self._last_subzone = state.subzone_hash
            if prewarm and self.cfg.prewarm:
                self.prewarm(state)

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

    # ---- pre-warm ---------------------------------------------------------------------------
    def prewarm(self, state: GameState) -> None:
        """Narrate this place in the background so a /lore loc here answers from the cache. Skipped
        while a narration is on screen or another pre-warm runs, so it never competes with one."""
        if self.worker is not None or (self.prewarm_worker is not None and self.prewarm_worker.isRunning()):
            return
        prompt = self.builder().location(state)
        key = prompt.cache_key
        if not key or key in self.cache:
            return
        w = LLMWorker(self.text, prompt.messages, prompt.max_tokens)
        self._prewarm_key, self._prewarm_buf = key, []
        w.token.connect(self._prewarm_buf.append)
        w.done.connect(lambda text, k=key, wk=w: self._prewarm_done(wk, k, text))
        w.failed.connect(lambda _err, wk=w: self._prewarm_end(wk))
        self.prewarm_worker = w
        w.start()

    def _prewarm_done(self, worker: LLMWorker, key: str, text: str) -> None:
        if worker is self.prewarm_worker and text.strip():
            self._remember(key, tidy(text))
        self._prewarm_end(worker)

    def _prewarm_end(self, worker: LLMWorker) -> None:
        if worker is self.prewarm_worker:
            self.prewarm_worker, self._prewarm_key = None, ""

    def _cancel_prewarm(self) -> None:
        if self.prewarm_worker is not None:
            self.prewarm_worker.cancel()
            self.prewarm_worker, self._prewarm_key = None, ""

    # ---- triggers ---------------------------------------------------------------------------
    def on_trigger(self, mode: Mode, state: GameState, shot: np.ndarray | None) -> None:
        self.on_state(state, prewarm=False)
        b = self.builder()
        if mode == Mode.LOCATION:
            self.run_prompt(b.location(state))
        elif mode == Mode.INSPECT:
            if shot is None:
                self.overlay.show_message("Inspect", "No screenshot was available.", mode="inspect")
                return
            tight, wide = inspect_crops(shot, state)
            if self.cfg.save_screenshots:
                self._save_crops(tight, wide)
            self.run_prompt(b.inspect(state, tight, wide))
        elif mode == Mode.NPC:
            probe = b.npc(state)
            if probe.note:
                self.overlay.show_message(probe.title, probe.note, mode="npc")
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
            self.overlay.show_message(prompt.title, prompt.note, mode=mode_name(prompt.mode))
            return
        if prompt.mode != Mode.NPC:
            self._pending_npc = None
        self.cancel()
        self._recall_index = None
        key = prompt.cache_key
        if key and key in self.cache:
            self.cache.move_to_end(key)
            text = self.cache[key]
            self.overlay.show_message(prompt.title, text, prompt.sources, mode=mode_name(prompt.mode))
            self._finished(prompt, text)
            return
        self._prompt, self._streamed = prompt, False
        self.overlay.begin(prompt.title, mode=mode_name(prompt.mode))
        if key and key == self._prewarm_key and self.prewarm_worker is not None:
            # The background narration of this very place is under way: show it instead of asking again.
            w, self.prewarm_worker, self._prewarm_key = self.prewarm_worker, None, ""
            w.token.disconnect()
            w.done.disconnect()
            w.failed.disconnect()
            if self._prewarm_buf:
                self._on_token("".join(self._prewarm_buf))
        else:
            self._cancel_prewarm()
            w = LLMWorker(self.vision if prompt.vision else self.text, prompt.messages, prompt.max_tokens)
        w.token.connect(self._on_token)
        w.done.connect(lambda text, p=prompt, wk=w: self._done(wk, p, text))
        w.failed.connect(lambda err, p=prompt, wk=w: self._failed(wk, p, err))
        self.worker = w
        if prompt.fallback and self.cfg.fallback_seconds > 0:
            self._fallback.start(int(self.cfg.fallback_seconds * 1000))
        if w.isFinished():  # an adopted pre-warm that ended before we connected
            if w.error:
                self._failed(w, prompt, w.error)
            else:
                self._done(w, prompt, w.result or "")
        elif not w.isRunning():
            w.start()

    def _on_token(self, tok: str) -> None:
        if not self._streamed:
            self._streamed = True
            self._fallback.stop()
        self.overlay.append(tok)

    def _show_fallback(self) -> None:
        if self._prompt is not None and not self._streamed:
            self.overlay.set_placeholder(self._prompt.fallback + "\n\n(The narrator gathers their thoughts…)")

    def _done(self, worker: LLMWorker, prompt: Prompt, text: str) -> None:
        if worker is not self.worker:
            return
        self.worker = None
        self._fallback.stop()
        text = tidy(text)
        if not text:
            self._failed(worker, prompt, "the model sent an empty reply", current=False)
            return
        self.overlay.finish(prompt.sources, text)
        if prompt.cache_key:
            self._remember(prompt.cache_key, text)
        self._finished(prompt, text)

    def _finished(self, prompt: Prompt, text: str) -> None:
        if self._pending_npc and prompt.mode == Mode.NPC:
            npc_id, line = self._pending_npc
            self.npc_history.setdefault(npc_id, []).append((line, text.strip()))
            del self.npc_history[npc_id][:-6]
            self._pending_npc = None
        self.history.appendleft({"title": prompt.title, "text": text, "sources": prompt.sources,
                                 "mode": mode_name(prompt.mode)})
        self.tidbits_seen.mark(prompt.tidbit_id)
        self.narration_finished.emit(text)

    def _failed(self, worker: LLMWorker, prompt: Prompt, err: str, current: bool = True) -> None:
        if current and worker is not self.worker:
            return
        self.worker = None
        self._fallback.stop()
        self.status.emit(err)
        if prompt.fallback and not self.overlay.text:
            # Model down or failing: the facts themselves, plainly.
            self.overlay.show_message(prompt.title, prompt.fallback, prompt.sources, note="The narrator is silent.",
                                      mode=mode_name(prompt.mode))
            self.history.appendleft({"title": prompt.title, "text": prompt.fallback, "sources": prompt.sources,
                                     "mode": mode_name(prompt.mode)})
            self.tidbits_seen.mark(prompt.tidbit_id)
        else:
            self.overlay.append(("\n\n" if self.overlay.text else "") + f"[The narrator is silent: {err}]")
            self.overlay.finish(prompt.sources)
        self._pending_npc = None
        self.narration_finished.emit("")

    def _remember(self, key: str, text: str) -> None:
        self.cache[key] = text
        self.cache.move_to_end(key)
        while len(self.cache) > max(1, self.cfg.cache_size):
            self.cache.popitem(last=False)

    def cancel(self) -> None:
        self._fallback.stop()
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
    def recall(self) -> None:
        """Show the last narration again; each further press while it is up steps one older."""
        if not self.history:
            self.overlay.show_message("Lorebook", "Nothing narrated yet.")
            return
        if self.worker is not None:
            return  # a narration is streaming; it becomes the newest entry when done
        if self.overlay.showing:
            idx = (self._recall_index if self._recall_index is not None else 0) + 1
            idx = 0 if idx >= len(self.history) else idx
        else:
            idx = 0
        self._recall_index = idx
        e = self.history[idx]
        self.overlay.show_message(e["title"], e["text"], e["sources"], note=f"{idx + 1} of {len(self.history)}",
                                  mode=e.get("mode", ""))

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
        self.cache.clear()  # prompts include the bio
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
        ctl.overlay.recall_hint = f"{pretty_key(cfg.hotkey_recall)} to recall"
        print(f"[lorebook] hotkeys: recall {cfg.hotkey_recall}, lock {cfg.hotkey_lock}, dismiss {cfg.hotkey_dismiss}, "
              f"quests {cfg.hotkey_quests}, bio {cfg.hotkey_bio}")
    else:
        print(f"[lorebook] {keys.error}; use the tray menu")
    keys._bridge = bridge  # keep a reference

    tray = None
    if QSystemTrayIcon.isSystemTrayAvailable():
        tray = QSystemTrayIcon(make_icon())
        menu = QMenu()
        for label, fn in (("Show last narration", ctl.recall), ("Quest log", ctl.quest_panel.toggle),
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
    ap.add_argument("--demo", choices=["location", "npc", "inspect"])
    ap.add_argument("--say", default="", help="with --demo npc: what the player says")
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
    ctl = Controller(cfg, db, ask_npc_line=args.demo is None)
    ctl.status.connect(lambda m: print(f"[lorebook] {m}"))
    keys, tray = setup_controls(app, ctl, cfg)
    app.aboutToQuit.connect(lambda: (keys.stop(), ctl.cancel(), ctl._cancel_prewarm()))

    if args.demo:
        mode, state, shot = demo_state(args.demo)
        ctl.narration_finished.connect(lambda text: print(text or "(no text)"))
        if args.once:
            ctl.overlay.dismissed.connect(app.quit)
        else:
            print(f"[lorebook] demo running: {cfg.hotkey_recall} or the tray shows it again; Ctrl+C or tray Quit to stop")
        if mode == Mode.NPC:
            ctl.on_state(state, prewarm=False)
            ctl.npc_say(state, args.say)
        else:
            ctl.on_trigger(mode, state, shot)
        return app.exec()

    from .capture import ScreenReader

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
