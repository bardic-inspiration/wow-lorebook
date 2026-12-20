"""The launcher: set up, start, check and debug the companion from one menu.

    python -m lorebook.wizard           # the menu (Lorebook.bat at the repo root opens this)
    python -m lorebook.wizard setup     # find llama-server, the model and the screen; write config.toml
    python -m lorebook.wizard start     # start llama-server (if set up) and the companion
    python -m lorebook.wizard check     # every diagnostic, starting llama-server if needed
    python -m lorebook.wizard strip     # read the compass or strip and save a picture
    python -m lorebook.wizard demo      # a demo narration, no game needed
    python -m lorebook.wizard stop      # stop a llama-server the launcher left running

llama-server runs in the background with no window of its own; its output and the companion's go to
~/.wow-lorebook/logs/. Leaving the menu stops the llama-server it started."""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable
from urllib.parse import urlparse

from . import config as cfgmod
from . import doctor, llamaserver, logs, screens

CORNERS = ("topleft", "topright", "bottomleft", "bottomright")
LLAMA_RELEASES = "https://github.com/ggml-org/llama.cpp/releases"
DB_RELEASES = "https://github.com/bardic-inspiration/wow-lorebook/releases"


def clean_path(text: str) -> str:
    """A pasted path without the quotes Windows' "Copy as path" adds."""
    return text.strip().strip('"').strip("'").strip()


class Console:
    """Questions and answers on the terminal; tests pass their own input and output functions."""

    def __init__(self, input_fn: Callable[[str], str] = input, print_fn: Callable[[str], None] = print):
        self._input = input_fn
        self._print = print_fn

    def say(self, text: str = "") -> None:
        self._print(text)

    def ask(self, prompt: str, default: str = "") -> str:
        shown = f"{prompt} [{default}]: " if default else f"{prompt}: "
        try:
            answer = self._input(shown).strip()
        except EOFError:
            answer = ""
        return answer or default

    def yes(self, prompt: str, default: bool = True) -> bool:
        answer = self.ask(f"{prompt} ({'Y/n' if default else 'y/N'})", "").lower()
        return default if not answer else answer.startswith("y")

    def number(self, prompt: str, default: int) -> int:
        while True:
            answer = self.ask(prompt, str(default))
            try:
                return int(answer)
            except ValueError:
                self.say("  Please type a whole number.")

    def pick(self, items: list[str], default: int = 1, letters: dict[str, str] | None = None) -> int | str:
        """Show numbered items (plus lettered actions); return the 1-based number or the letter."""
        letters = letters or {}
        for i, item in enumerate(items, 1):
            self.say(f"  {i}  {item}")
        for key, label in letters.items():
            self.say(f"  {key}  {label}")
        while True:
            answer = self.ask("Choose", str(default) if items else next(iter(letters), "")).lower()
            if answer in letters:
                return answer
            if answer.isdigit() and 1 <= int(answer) <= len(items):
                return int(answer)
            self.say("  That isn't one of the choices.")


def browse_file(title: str, pattern: str) -> str:
    """A native file dialog (Qt); "" if cancelled or unavailable."""
    try:
        from PyQt6.QtWidgets import QApplication, QFileDialog

        app = QApplication.instance() or QApplication(sys.argv[:1])  # noqa: F841 - must exist
        path, _ = QFileDialog.getOpenFileName(None, title, str(Path.home()), pattern)
        return path or ""
    except Exception:  # noqa: BLE001 - no display or no Qt: fall back to typing
        return ""


class Wizard:
    def __init__(self, path: Path | None = None, con: Console | None = None,
                 find_exe=llamaserver.find_exe, find_models=llamaserver.find_models,
                 list_monitors=screens.list_monitors, browse=browse_file):
        self.path = cfgmod.config_path(path)
        self.con = con or Console()
        self.find_exe = find_exe
        self.find_models = find_models
        self.list_monitors = list_monitors
        self.browse = browse
        self.cfg = self._load()
        self.server: llamaserver.ServerProcess | None = None  # one this launcher started

    def _load(self) -> cfgmod.Config:
        try:
            return cfgmod.load(self.path)
        except Exception as exc:  # noqa: BLE001
            self.con.say(f"Your settings file {self.path} can't be read ({exc}); setup will write a new one "
                         f"and keep the old one as config.toml.bak.")
            return cfgmod.Config()

    # ---- setup ---------------------------------------------------------------------------
    def needs_setup(self) -> bool:
        return not self.path.exists() or (not self.cfg.server.exe and llamaserver.health(self.cfg.text.url) != 200)

    def setup(self) -> Path:
        c = self.con
        c.say("\n=== Setup ===")
        c.say("Four short steps. Press Enter to take the answer in [brackets].\n")
        self.step_database()
        self.step_server()
        if self.cfg.server.exe:
            self.step_model()
            self.step_server_settings()
        self.step_screen()
        saved = cfgmod.save(self.cfg, self.path)
        c.say(f"\nSaved your settings to {saved}")
        return saved

    def _choose_file(self, what: str, found: list[str], current: str, pattern: str,
                     skip_label: str | None = None) -> str | None:
        """Pick one of `found`, paste a path, or browse. None = skip."""
        c = self.con
        default = found.index(current) + 1 if current in found else 1
        letters = {"p": "Paste a path", "b": "Browse for the file"}
        if skip_label:
            letters["s"] = skip_label
        while True:
            choice = c.pick(found, default, letters)
            if isinstance(choice, int):
                return found[choice - 1]
            if choice == "s":
                return None
            path = clean_path(c.ask(f"Path to {what}") if choice == "p" else self.browse(f"Find {what}", pattern))
            if path and Path(path).is_file():
                return str(Path(path))
            c.say(f"  No file at {path!r}." if path else "  Nothing chosen.")

    def step_database(self) -> None:
        c = self.con
        c.say("Step 1: the lore database")
        current = Path(self.cfg.db_path)
        local = cfgmod.REPO / "data" / "lorebook-local.sqlite"
        if current.exists():
            c.say(f"  Found {current}")
            if local.exists() and current.resolve() != local.resolve() and \
                    c.yes(f"  You also have a local build with the game's own text ({local.name}). Use it?", False):
                self.cfg.db_path = str(local)
            return
        found = sorted({str(p) for p in (list((cfgmod.REPO / "data").glob("*.sqlite")) +
                                         list((Path.home() / "Downloads").glob("lorebook*.sqlite")))})
        if found:
            c.say(f"  No database at {current}. These look like it:")
            chosen = self._choose_file("lorebook.sqlite", found, "", "SQLite (*.sqlite)", "Leave it for now")
            if chosen:
                self.cfg.db_path = chosen
            return
        c.say(f"  No database yet. Download lorebook.sqlite from the newest db- release at\n  {DB_RELEASES}\n"
              f"  and save it as {cfgmod.REPO / 'data' / 'lorebook.sqlite'}. Then run setup again.")

    def step_server(self) -> None:
        c = self.con
        s = self.cfg.server
        c.say("\nStep 2: llama-server (llama.cpp)")
        c.say("  Looking in the usual places...")
        hints = [Path(s.exe)] if s.exe else []
        found = [str(p) for p in self.find_exe(hints)]
        if found:
            c.say("  Found these. Which one should start the model?")
        else:
            c.say(f"  Didn't find llama-server. Get a release zip from {LLAMA_RELEASES}\n"
                  "  (the Vulkan build suits most graphics cards), unzip it, then paste the path to\n"
                  "  llama-server.exe here or browse for it.")
        chosen = self._choose_file("llama-server", found, s.exe, "llama-server (llama-server*)",
                                   "Skip: I start llama-server myself")
        s.exe = chosen or ""
        if not s.exe:
            c.say("  OK. Start llama-server yourself before you start the narrator.")

    def step_model(self) -> None:
        c = self.con
        s = self.cfg.server
        c.say("\nStep 3: the model")
        c.say("  Looking for .gguf files...")
        extra = [Path(s.exe).parent, Path(s.exe).parent.parent] + ([Path(s.model).parent] if s.model else [])
        roots = llamaserver.default_roots() + [p for p in extra if p.is_dir()]
        ggufs = self.find_models(roots)
        models = [g for g in ggufs if not g.is_mmproj]
        labels = []
        for g in models:
            rank = llamaserver._rank(g.path.name)
            note = "  <- recommended" if rank == 0 else ("  <- light option" if rank < len(llamaserver.PREFERRED)
                                                           else "")
            labels.append(g.label + note)
        if not models:
            c.say("  Didn't find any. Gemma 4 E4B (Q4_0 GGUF and its mmproj) is the recommended model;\n"
                  "  see the README's model section. Paste the path or browse for it.")
        paths = [str(g.path) for g in models]
        c.say("  Which model?" if models else "")
        current = s.model if s.model in paths else ""
        default = paths.index(current) + 1 if current else 1
        letters = {"p": "Paste a path", "b": "Browse for the file"}
        while True:
            choice = c.pick(labels, default, letters)
            if isinstance(choice, int):
                s.model = paths[choice - 1]
                break
            path = clean_path(c.ask("Path to the .gguf model") if choice == "p"
                              else self.browse("Find the model", "GGUF model (*.gguf)"))
            if path and Path(path).is_file():
                s.model = str(Path(path))
                break
            c.say(f"  No file at {path!r}." if path else "  Nothing chosen.")
        proj = llamaserver.pair_mmproj(Path(s.model), ggufs)
        projs = [str(g.path) for g in ggufs if g.is_mmproj]
        if proj and c.yes(f"  Vision projector for Inspect: {proj.name} (in {proj.parent}). Use it?", True):
            s.mmproj = str(proj)
            return
        c.say("  Pick the model's vision projector (mmproj), so Inspect can see the screen:")
        chosen = self._choose_file("the mmproj .gguf", projs, s.mmproj, "GGUF projector (*.gguf)",
                                   "No projector (no Inspect)")
        s.mmproj = chosen or ""

    def step_server_settings(self) -> None:
        c = self.con
        s = self.cfg.server
        c.say(f"\n  Server settings: port {s.port}, GPU layers {s.gpu_layers}, context {s.ctx}, "
              f"thinking {'off' if s.reasoning_off else 'on'}{', extra: ' + s.extra_args if s.extra_args else ''}")
        if c.yes("  Change these?", False):
            s.port = c.number("  Port", s.port)
            s.gpu_layers = c.number("  GPU layers (lower it if the GPU runs out of memory)", s.gpu_layers)
            s.ctx = c.number("  Context size", s.ctx)
            s.reasoning_off = c.yes("  Pass --reasoning off (keep this on for Gemma 4 and Qwen 3)?", s.reasoning_off)
            s.extra_args = c.ask("  Extra llama-server arguments (Enter for none)", s.extra_args)
        for ep in (self.cfg.text, self.cfg.vision):
            if (urlparse(ep.url).hostname or "") in ("127.0.0.1", "localhost"):
                ep.url = f"http://127.0.0.1:{s.port}"

    def step_screen(self) -> None:
        c = self.con
        c.say("\nStep 4: the screen")
        try:
            monitors = self.list_monitors()
        except Exception as exc:  # noqa: BLE001
            c.say(f"  Can't list monitors here ({exc}); keeping monitor {self.cfg.monitor}.")
            monitors = []
        if len(monitors) == 1:
            m = monitors[0]
            self.cfg.monitor = m["index"]
            c.say(f"  One monitor ({m['width']}x{m['height']}), so the signal is read there.")
        elif monitors:
            c.say("  Which monitor is the game on?")
            labels = [f"{m['width']}x{m['height']} at {m['left']},{m['top']}" for m in monitors]
            idx = [m["index"] for m in monitors]
            default = idx.index(self.cfg.monitor) + 1 if self.cfg.monitor in idx else 1
            self.cfg.monitor = idx[int(c.pick(labels, default)) - 1]
        c.say("  The compass is found wherever it is. If you use the strip instead (/lore style strip),")
        c.say("  which corner is it in? (In game, /lore corner sets it; it's also where the reader looks first.)")
        default = CORNERS.index(self.cfg.corner) + 1 if self.cfg.corner in CORNERS else 1
        self.cfg.corner = CORNERS[int(c.pick(list(CORNERS), default)) - 1]

    # ---- llama-server ----------------------------------------------------------------------
    def ensure_server(self) -> bool:
        """Make sure a model server answers at the text URL, starting llama-server if it's set up."""
        c = self.con
        url = self.cfg.text.url
        status = llamaserver.health(url)
        if status == 200:
            c.say(f"llama-server is running at {url}.")
            return True
        if status == 503:
            c.say(f"llama-server at {url} is loading its model...")
            return self._wait_health(url)
        s = self.cfg.server
        problems = llamaserver.missing_files(s)
        if problems:
            c.say(f"Nothing answers at {url}, and the launcher can't start llama-server:")
            for p in problems:
                c.say(f"  - {p}")
            return False
        port = urlparse(url).port
        if port and port != s.port:
            c.say(f"Note: the text URL ({url}) uses port {port}, but llama-server is set to port {s.port}. "
                  f"Run setup again to line them up.")
        if llamaserver.port_in_use(s.port):
            c.say(f"Port {s.port} is taken by a program that isn't answering like llama-server. Close it, "
                  f"or pick another port in setup (Change server settings).")
            return False
        self.server = llamaserver.ServerProcess(s, logs.fresh_log("llama-server"))
        c.say(f"Starting llama-server with {Path(s.model).name}...")
        try:
            self.server.start()
        except OSError as exc:
            c.say(f"Couldn't start {s.exe}: {exc}\nRun setup again to pick llama-server.")
            self.server = None
            return False
        dots = {"n": 0}

        def tick(elapsed: float) -> None:
            if int(elapsed) // 5 > dots["n"]:
                dots["n"] = int(elapsed) // 5
                c.say(f"  still loading ({int(elapsed)} s)...")

        if self.server.wait_ready(tick=tick):
            c.say(f"llama-server is ready at {self.server.url}. Its log: {self.server.log_path}")
            return True
        self._explain_failure()
        return False

    def _wait_health(self, url: str, timeout: float = 180.0) -> bool:
        start = time.monotonic()
        while time.monotonic() - start < timeout:
            status = llamaserver.health(url)
            if status == 200:
                self.con.say("Ready.")
                return True
            if status is None:
                break
            time.sleep(1)
        self.con.say(f"llama-server at {url} didn't become ready.")
        return False

    def _explain_failure(self) -> None:
        c = self.con
        assert self.server is not None
        text = self.server.log_text()
        alive = self.server.alive()
        self.server.stop()
        c.say("llama-server " + ("didn't get ready in time." if alive else "stopped before it was ready."))
        hints = llamaserver.diagnose_log(text)
        for h in hints:
            c.say(f"  Fix: {h}")
        if not hints:
            c.say("  The log doesn't say why. Its last lines:")
        c.say("  " + "\n  ".join(logs.tail(self.server.log_path, 12).splitlines()))
        c.say(f"  Full log: {self.server.log_path}")
        self.server = None

    def stop_server(self) -> None:
        if self.server:
            self.con.say("Stopping llama-server...")
            self.server.stop()
            self.server = None

    def stop_leftover(self) -> None:
        pid = llamaserver.recorded_pid()
        if pid is None:
            self.con.say("No llama-server started by the launcher is running.")
            return
        llamaserver.stop_pid(pid)
        self.con.say(f"Stopped llama-server (process {pid}).")

    # ---- running things --------------------------------------------------------------------
    def run_logged(self, cmd: list[str], name: str) -> int:
        """Run a command in this window, its output shown and saved to logs/<name>.log."""
        log_path = logs.fresh_log(name)
        env = {**os.environ, "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8"}
        with open(log_path, "w", encoding="utf-8", errors="replace") as log:
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                    encoding="utf-8", errors="replace", env=env, cwd=str(cfgmod.REPO / "companion"))
            try:
                assert proc.stdout is not None
                for line in proc.stdout:
                    self.con.say(line.rstrip("\n"))
                    log.write(line)
                    log.flush()
            except KeyboardInterrupt:
                self.con.say("Stopping...")
            try:
                code = proc.wait(15)
            except subprocess.TimeoutExpired:
                proc.terminate()
                code = proc.wait(5)
        self.con.say(f"(log saved to {log_path})")
        return code

    def preflight(self) -> bool:
        """Database and monitor checks before the companion starts, with a fix offered."""
        c = self.con
        if not Path(self.cfg.db_path).exists():
            check = doctor.check_database(self.cfg)
            c.say(f"Can't start: {check.detail}.\n  Fix: {check.fix}")
            return False
        try:
            monitors = self.list_monitors()
            screens.check_monitor(self.cfg.monitor, monitors)
        except screens.MonitorError as exc:
            c.say(str(exc))
            if not monitors:
                return False
            first = monitors[0]
            if c.yes(f"Use monitor {first['index']} ({first['width']}x{first['height']}) instead?", True):
                self.cfg.monitor = first["index"]
                cfgmod.save(self.cfg, self.path)
            else:
                return False
        except Exception:  # noqa: BLE001 - can't list monitors; let the companion report it
            pass
        return True

    def companion_cmd(self, *extra: str) -> list[str]:
        return [sys.executable, "-m", "lorebook.app", "--config", str(self.path), *extra]

    def start(self) -> int:
        c = self.con
        c.say("\n=== Starting the narrator ===")
        if not self.preflight() or not self.ensure_server():
            return 1
        c.say("\nStarting the companion. In game, use /lore loc, /lore npc or /lore inspect.")
        c.say("To stop: Quit in the tray icon's menu, or press Ctrl+C here.\n")
        return self.run_logged(self.companion_cmd(), "companion")

    def demo(self) -> int:
        self.con.say("\n=== Demo narration (no game needed) ===")
        if not Path(self.cfg.db_path).exists() or not self.ensure_server():
            if not Path(self.cfg.db_path).exists():
                self.con.say(f"Can't run the demo: no database at {self.cfg.db_path}.")
            return 1
        self.con.say("Showing Nesingwary's Expedition from the lore library; the panel shows at the bottom of the screen and closes when it fades.")
        return self.run_logged(self.companion_cmd("--demo", "location", "--once"), "demo")

    def check(self) -> int:
        c = self.con
        c.say("\n=== Checking everything ===")
        if llamaserver.health(self.cfg.text.url) != 200 and self.cfg.server.exe:
            self.ensure_server()
        report = doctor.format_report(doctor.run_checks(self.cfg, self.path))
        c.say(report)
        c.say(f"\nReport saved to {doctor.save_report(report)}")
        return 0

    def strip(self, delay: int = 5) -> int:
        c = self.con
        c.say("\n=== Signal test ===")
        c.say("Have the game running with the addon on. Switch to the game window now;")
        c.say("make sure this window doesn't cover the compass (top centre) or the strip's corner.")
        for left in range(delay, 0, -1):
            c.say(f"  reading in {left}...")
            time.sleep(1)
        check = doctor.check_strip(self.cfg)
        c.say(doctor.format_report([check]))
        if c.yes("Watch the signal live (Ctrl+C to stop)?", False):
            self.run_logged([sys.executable, "-m", "lorebook.bridge", "--corner", self.cfg.corner,
                             "--monitor", str(self.cfg.monitor)], "bridge")
        return 0 if check.status == doctor.OK else 1

    def bundle(self) -> int:
        c = self.con
        c.say("\n=== Debug report ===")
        report = doctor.format_report(doctor.run_checks(self.cfg, self.path))
        c.say(report)
        path = doctor.make_bundle(report + "\n\n" + doctor.dump_config(self.cfg, self.path), self.path)
        c.say(f"\nSaved {path}\nIt holds this report, your settings, the recent logs and signal pictures.")
        return 0

    def settings(self) -> int:
        c = self.con
        c.say("\n" + doctor.dump_config(self.cfg, self.path))
        c.say(f"\nLogs and pictures: {logs.logs_dir()}")
        if os.name == "nt" and c.yes("Open the settings folder?", False):
            os.startfile(str(self.path.parent))  # noqa: S606 - the user's own folder
        return 0

    # ---- the menu --------------------------------------------------------------------------
    MENU = (("Start the narrator", "start"), ("Check everything", "check"), ("Test the signal", "strip"),
            ("Try a demo narration", "demo"), ("Run setup again", "setup"),
            ("Show settings and log folder", "settings"), ("Make a debug report (zip)", "bundle"),
            ("Stop a llama-server left running", "stop"))

    def run(self, command: str | None = None) -> int:
        actions = {"start": self.start, "check": self.check, "strip": self.strip, "demo": self.demo,
                   "setup": lambda: (self.setup(), 0)[1], "settings": self.settings, "bundle": self.bundle,
                   "stop": lambda: (self.stop_leftover(), 0)[1]}
        try:
            if command:
                if command not in actions:
                    self.con.say(f"Unknown command {command!r}; use one of: {', '.join(actions)}")
                    return 2
                if command in ("start", "demo") and self.needs_setup():
                    self.setup()
                return actions[command]()
            self.con.say("WoW Lorebook launcher")
            if self.needs_setup():
                self.con.say("No setup yet, so let's do that first (about a minute).")
                self.setup()
            while True:
                self.con.say("\nWhat next?")
                choice = self.con.pick([label for label, _ in self.MENU], 1, {"q": "Quit"})
                if choice == "q":
                    return 0
                try:
                    actions[self.MENU[int(choice) - 1][1]]()
                except KeyboardInterrupt:
                    self.con.say("\nStopped.")
        finally:
            self.stop_server()


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    path = None
    if "--config" in argv:
        i = argv.index("--config")
        path = Path(argv[i + 1])
        argv = argv[:i] + argv[i + 2:]
    try:
        return Wizard(path).run(argv[0] if argv else None)
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
