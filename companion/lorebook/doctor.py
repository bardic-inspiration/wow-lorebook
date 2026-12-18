"""Diagnostics: check every part of the setup and say in plain words what's wrong and how to fix it.

    python -m lorebook.doctor                 # all checks except the strip
    python -m lorebook.doctor --strip         # also read the strip (have the game in front)
    python -m lorebook.doctor --strip-only    # just the strip, with a saved picture of the corner
    python -m lorebook.doctor --model         # just the model servers
    python -m lorebook.doctor --config-dump   # every setting, and whether it came from config.toml
    python -m lorebook.doctor --bundle        # all checks, then a zip of logs and pictures to share

The launcher (`python -m lorebook.wizard`) runs these from its menu. Reports, strip pictures and
the zip go to ~/.wow-lorebook/logs/."""
from __future__ import annotations

import argparse
import importlib
import json
import sqlite3
import sys
import time
import tomllib
import urllib.request
import zipfile
from dataclasses import asdict, dataclass, fields
from datetime import datetime
from pathlib import Path

import numpy as np

from . import config as cfgmod
from . import llamaserver, logs, screens

OK, WARN, FAIL, INFO = "ok", "warn", "fail", "info"
MARK = {OK: "[ OK ]", WARN: "[WARN]", FAIL: "[FAIL]", INFO: "[INFO]"}


@dataclass
class Check:
    name: str
    status: str
    detail: str = ""
    fix: str = ""


def stamp() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S")


# ---- the PC and the companion -------------------------------------------------------------

def check_python() -> Check:
    v = sys.version_info
    text = f"Python {v.major}.{v.minor}.{v.micro} at {sys.executable}"
    if v < (3, 11):
        return Check("Python", FAIL, text, "Install Python 3.11 or newer, then run the launcher again.")
    return Check("Python", OK, text)


def check_packages() -> list[Check]:
    out = []
    for module, package, needed in (("numpy", "numpy", True), ("mss", "mss", True), ("PyQt6", "PyQt6", True),
                                    ("PIL", "Pillow", True), ("pynput", "pynput", False)):
        try:
            mod = importlib.import_module(module)
            out.append(Check(f"Package {package}", OK, getattr(mod, "__version__", "installed")))
        except Exception as exc:  # noqa: BLE001 - any import failure is the finding
            if needed:
                out.append(Check(f"Package {package}", FAIL, f"can't import: {exc}",
                                 "Close this window and double-click Lorebook.bat; it reinstalls the packages."))
            else:
                out.append(Check(f"Package {package}", WARN, "not installed, so there are no global hotkeys",
                                 "Use the tray icon's menu, or reinstall with: pip install -e \".[hotkeys]\""))
    return out


def unknown_keys(data: dict) -> list[str]:
    top = {f.name for f in fields(cfgmod.Config)}
    sections = {"text": cfgmod.Endpoint, "vision": cfgmod.Endpoint, "server": cfgmod.Server}
    out = [k for k in data if k not in top]
    for name, cls in sections.items():
        if isinstance(data.get(name), dict):
            known = {f.name for f in fields(cls)}
            out += [f"{name}.{k}" for k in data[name] if k not in known]
    return out


def check_config(path: Path) -> Check:
    if not path.exists():
        return Check("Settings file", WARN, f"{path} doesn't exist yet, so the defaults are used",
                     "Run setup from the launcher; it writes this file.")
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        cfgmod.load(path)
    except (tomllib.TOMLDecodeError, ValueError, TypeError) as exc:
        return Check("Settings file", FAIL, f"{path} can't be read: {exc}",
                     "Fix that line, or run setup again (it keeps the old file as config.toml.bak).")
    bad = unknown_keys(data)
    if bad:
        return Check("Settings file", WARN, f"{path}: these keys mean nothing and are ignored: {', '.join(bad)}",
                     "Check their spelling against the README's Settings table.")
    return Check("Settings file", OK, str(path))


def check_database(cfg: cfgmod.Config) -> Check:
    path = Path(cfg.db_path)
    if not path.exists():
        return Check("Lore database", FAIL, f"not found at {path}",
                     "Download lorebook.sqlite from the repo's latest db- release and save it there, "
                     "or run setup to point at the file you have.")
    try:
        conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
        counts = {}
        for t in ("zones", "fact_cards", "tidbits", "quests", "npcs"):
            try:
                counts[t] = conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            except sqlite3.OperationalError:  # an older database without that table
                counts[t] = 0
        try:
            row = conn.execute("SELECT value FROM meta WHERE key='build'").fetchone()
        except sqlite3.OperationalError:
            row = None
        conn.close()
    except sqlite3.Error as exc:
        return Check("Lore database", FAIL, f"{path} can't be opened: {exc}",
                     "The file may be damaged or unfinished; download it again.")
    mode = row[0] if row else "unknown"
    size = path.stat().st_size / 1e6
    detail = f"{path} ({size:.0f} MB, {mode} build): " + ", ".join(f"{v} {k}" for k, v in counts.items())
    if not counts["zones"] or not counts["quests"]:
        return Check("Lore database", FAIL, detail, "This database is empty; download or rebuild it.")
    return Check("Lore database", OK, detail)


def check_server_files(cfg: cfgmod.Config) -> Check:
    s = cfg.server
    if not s.exe and not s.model:
        return Check("llama-server files", INFO, "not set up; the launcher won't start llama-server for you",
                     "Run setup to pick llama-server and a model, or keep starting it yourself.")
    problems = llamaserver.missing_files(s)
    if problems:
        return Check("llama-server files", FAIL, " ".join(problems))
    detail = f"{Path(s.exe).name}, model {Path(s.model).name}" + (f", projector {Path(s.mmproj).name}" if s.mmproj
                                                                  else ", no projector (no Inspect)")
    return Check("llama-server files", OK if s.mmproj else WARN, detail,
                 "" if s.mmproj else "Pick the model's mmproj file in setup so Inspect works.")


# ---- the model servers ---------------------------------------------------------------------

def _models(url: str) -> list[str]:
    base = url.rstrip("/").removesuffix("/v1/chat/completions").removesuffix("/v1")
    try:
        with urllib.request.urlopen(base + "/v1/models", timeout=3) as r:
            data = json.loads(r.read())
        return [m.get("id", "?") for m in data.get("data", [])]
    except Exception:  # noqa: BLE001 - optional detail
        return []


def check_endpoint(name: str, ep: cfgmod.Endpoint, vision: bool = False) -> Check:
    from .llm import THINKING, ChatClient, LLMError, image_part

    label = f"{name.capitalize()} model"
    status = llamaserver.health(ep.url)
    if status is None:
        return Check(label, FAIL, f"nothing answers at {ep.url}",
                     "Start the narrator from the launcher (it starts llama-server), or start llama-server "
                     "yourself; check the port matches the URL in config.toml.")
    if status == 503:
        return Check(label, WARN, f"{ep.url} is still loading the model", "Wait a few seconds and check again.")
    if status != 200:
        return Check(label, FAIL, f"{ep.url}/health answered {status}", "Look at the llama-server log for why.")
    loaded = ", ".join(_models(ep.url)) or "unknown model"
    client = ChatClient(ep)
    content: object = "Reply with the single word: ready"
    if vision:
        img = np.zeros((64, 64, 3), np.uint8)
        img[..., 0] = 220
        content = [{"type": "text", "text": "What colour is this picture? Answer in one word."}, image_part(img)]
    t0 = time.monotonic()
    first = None
    text = ""
    try:
        for tok in client.stream([{"role": "user", "content": content}], max_tokens=8):
            first = first if first is not None else time.monotonic() - t0
            text += tok
    except LLMError as exc:
        msg = str(exc)
        if msg == THINKING:
            return Check(label, FAIL, f"{loaded} at {ep.url} thinks before it answers",
                         "Start llama-server with --reasoning off (setup's server settings: reasoning_off = true).")
        if vision and ("image" in msg.lower() or "mmproj" in msg.lower() or "multimodal" in msg.lower()):
            return Check(label, FAIL, f"{loaded} at {ep.url} can't read pictures: {msg[:160]}",
                         "Start llama-server with --mmproj and the model's projector file (pick it in setup).")
        return Check(label, FAIL, f"chat with {ep.url} failed: {msg[:200]}", "Look at the llama-server log for why.")
    total = time.monotonic() - t0
    if not text.strip():
        return Check(label, FAIL, f"{loaded} at {ep.url} sent an empty reply",
                     "Make sure llama-server runs with --reasoning off, then check again.")
    detail = (f"{loaded} at {ep.url} answered {text.strip()[:40]!r}: first word in {first or total:.2f} s, "
              f"done in {total:.2f} s")
    return Check(label, OK, detail)


# ---- the screen and the strip --------------------------------------------------------------

def check_monitors(cfg: cfgmod.Config) -> Check:
    try:
        monitors = screens.list_monitors()
    except Exception as exc:  # noqa: BLE001 - no display, no mss
        return Check("Monitors", WARN, f"can't list monitors here: {exc}")
    names = ", ".join(f"{m['index']}: {m['width']}x{m['height']}" for m in monitors)
    try:
        screens.check_monitor(cfg.monitor, monitors)
    except screens.MonitorError as exc:
        return Check("Monitors", FAIL, str(exc), "Run setup and pick the monitor the game is on.")
    return Check("Monitors", OK, f"reading monitor {cfg.monitor}, {cfg.corner} corner (monitors {names})")


def colour_hint(img: np.ndarray, tol: int = 3) -> tuple[tuple[int, int, int] | None, int, str]:
    """(closest pixel to the strip's header colour, how far off it is, a plain-words hint)."""
    from . import protocol

    header = getattr(protocol, "HEADER_RGB", None)
    if header is None or img.size == 0:
        return None, -1, ""
    ref = np.array(header, dtype=np.int16)
    diff = np.abs(img[..., :3].astype(np.int16) - ref).max(axis=-1)
    y, x = np.unravel_index(np.argmin(diff), diff.shape)
    px = tuple(int(v) for v in img[y, x, :3])
    off = int(diff[y, x])
    if off <= tol:
        return px, off, "The strip's first cell is there with its exact colour."
    if off > 60:
        return px, off, ("Nothing like the strip's colours is in that corner. Is the game in front, in Windowed "
                         "(Fullscreen), with the addon on (/lore show)? Is the corner right (/lore corner) and "
                         "the monitor the game is on?")
    lighter = sum(px) > sum(header) and all(p >= h - 4 for p, h in zip(px, header))
    darker = sum(px) < sum(header) and all(p <= h + 4 for p, h in zip(px, header))
    if lighter:
        hint = ("The strip is there but lighter than the addon drew it. In-game Gamma, Brightness or Contrast "
                "(System > Graphics) not at their defaults, or Windows HDR, lightens it.")
    elif darker:
        hint = ("The strip is there but darker than the addon drew it. Check in-game Gamma, Brightness and "
                "Contrast, and Windows colour profiles.")
    else:
        hint = ("The strip is there but its colours are shifted. Night light, colour filters or the graphics "
                "driver's vibrance or colour settings change it.")
    return px, off, f"{hint} Header drawn as {tuple(header)}, seen as {px}, off by {off}."


def grab_corner(corner: str, monitor: int, width: int = 240, height: int = 40) -> np.ndarray:
    """An RGB picture of the screen corner, wider than the strip so its surroundings show."""
    import mss

    mon = screens.check_monitor(monitor)
    left = mon["left"] + (0 if "left" in corner else mon["width"] - width)
    top = mon["top"] + (0 if corner.startswith("top") else mon["height"] - height)
    with mss.mss() as sct:
        shot = sct.grab({"left": left, "top": top, "width": width, "height": height})
    return np.asarray(shot)[..., [2, 1, 0]].copy()


def save_picture(img: np.ndarray, out_dir: Path, scale: int = 8) -> Path:
    from PIL import Image

    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"strip-{stamp()}.png"
    im = Image.fromarray(img.astype(np.uint8), "RGB")
    im.resize((im.width * scale, im.height * scale), Image.NEAREST).save(path)
    return path


def read_strip(corner: str, monitor: int, tries: int = 10, interval: float = 0.1):
    """(state, error) from the companion's own reader, trying for about a second."""
    from .capture import ScreenReader

    reader = ScreenReader(corner, monitor)
    error = None
    for _ in range(tries):
        state = reader.read()
        if state is not None:
            return state, None
        error = getattr(reader, "last_error", None)
        time.sleep(interval)
    return None, error or "no frame"


def check_strip(cfg: cfgmod.Config, out_dir: Path | None = None) -> Check:
    """Read the strip the way the companion does; save a picture of the corner either way."""
    from .bridge import describe

    out_dir = out_dir or logs.logs_dir()
    try:
        screens.check_monitor(cfg.monitor)
        img = grab_corner(cfg.corner, cfg.monitor)
    except screens.MonitorError as exc:
        return Check("Strip", FAIL, str(exc), "Run setup and pick the monitor the game is on.")
    except Exception as exc:  # noqa: BLE001 - no display
        return Check("Strip", FAIL, f"can't take a screenshot here: {exc}")
    picture = save_picture(img, out_dir)
    state, error = read_strip(cfg.corner, cfg.monitor)
    if state is not None:
        return Check("Strip", OK, f"decoded: {describe(state)}. Picture: {picture}")
    _, _, hint = colour_hint(img)
    return Check("Strip", FAIL, f"not decoded ({error}). Picture: {picture}",
                 hint or "Look at the saved picture to see what is in the corner.")


# ---- reports -------------------------------------------------------------------------------

def dump_config(cfg: cfgmod.Config, path: Path) -> str:
    """Every setting with its value, marked `*` where config.toml sets it."""
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except tomllib.TOMLDecodeError:
        data = {}
    lines = [f"Settings from {path}{'' if path.exists() else ' (missing: all defaults)'}",
             "  * = set in the file; the rest are defaults", ""]
    flat = asdict(cfg)
    for k, v in flat.items():
        if not isinstance(v, dict):
            lines.append(f"  {'*' if k in data else ' '} {k} = {v!r}")
    for section in cfgmod.SECTIONS:
        lines.append(f"  [{section}]")
        given = data.get(section, {}) if isinstance(data.get(section), dict) else {}
        for k, v in flat[section].items():
            lines.append(f"    {'*' if k in given else ' '} {k} = {v!r}")
    return "\n".join(lines)


def run_checks(cfg: cfgmod.Config, path: Path, strip: bool = False, models: bool = True,
               basics: bool = True) -> list[Check]:
    out: list[Check] = []
    if basics:
        out += [check_python(), *check_packages(), check_config(path), check_database(cfg),
                check_server_files(cfg), check_monitors(cfg)]
    if models:
        out.append(check_endpoint("text", cfg.text))
        out.append(check_endpoint("vision", cfg.vision, vision=True))
    if strip:
        out.append(check_strip(cfg))
    return out


def format_report(checks: list[Check]) -> str:
    lines = []
    for c in checks:
        lines.append(f"{MARK[c.status]} {c.name}: {c.detail}")
        if c.fix and c.status in (FAIL, WARN, INFO):
            lines.append(f"       Fix: {c.fix}")
    fails = sum(c.status == FAIL for c in checks)
    warns = sum(c.status == WARN for c in checks)
    lines.append("")
    lines.append("All good." if not fails and not warns else
                 f"{fails} problem(s) and {warns} warning(s); the Fix lines say what to do.")
    return "\n".join(lines)


def save_report(text: str, out_dir: Path | None = None) -> Path:
    out_dir = out_dir or logs.logs_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"doctor-{stamp()}.txt"
    path.write_text(text + "\n", encoding="utf-8")
    return path


def make_bundle(report: str, cfg_path: Path, out_dir: Path | None = None) -> Path:
    """A zip with this report, the settings, the recent logs and strip pictures, for debugging."""
    out_dir = out_dir or logs.logs_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"report-{stamp()}.zip"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("report.txt", report + "\n")
        if cfg_path.exists():
            z.write(cfg_path, "config.toml")
        for f in sorted(out_dir.glob("*.log")):
            z.write(f, f"logs/{f.name}")
        for f in sorted(out_dir.glob("strip-*.png"))[-3:]:
            z.write(f, f"pictures/{f.name}")
    return path


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", help="path to config.toml (default ~/.wow-lorebook/config.toml)")
    ap.add_argument("--strip", action="store_true", help="also read the strip")
    ap.add_argument("--strip-only", action="store_true", help="only read the strip, and save a picture")
    ap.add_argument("--model", action="store_true", help="only check the model servers")
    ap.add_argument("--config-dump", action="store_true", help="print every setting and where it came from")
    ap.add_argument("--bundle", action="store_true", help="also zip the report, settings, logs and pictures")
    args = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")

    path = cfgmod.config_path(args.config)
    try:
        cfg = cfgmod.load(path)
    except Exception as exc:  # noqa: BLE001 - a broken file is itself a finding
        print(format_report([check_config(path)]) + f"\n({exc})")
        return 1
    if args.config_dump:
        print(dump_config(cfg, path))
        return 0
    if args.strip_only:
        checks = run_checks(cfg, path, strip=True, models=False, basics=False)
    elif args.model:
        checks = run_checks(cfg, path, models=True, basics=False)
    else:
        checks = run_checks(cfg, path, strip=args.strip)
    report = format_report(checks)
    print(report)
    saved = save_report(report)
    print(f"\nReport saved to {saved}")
    if args.bundle:
        print(f"Bundle saved to {make_bundle(report + chr(10) * 2 + dump_config(cfg, path), path)}")
    return 1 if any(c.status == FAIL for c in checks) else 0


if __name__ == "__main__":
    sys.exit(main())
