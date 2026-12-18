"""Companion settings, read from a TOML file (default: ~/.wow-lorebook/config.toml).

Every key is optional; missing keys keep the defaults below. `python -m lorebook.app --write-config`
writes a commented default file."""
from __future__ import annotations

import tomllib
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

HOME = Path.home() / ".wow-lorebook"
REPO = Path(__file__).resolve().parents[2]


@dataclass
class Endpoint:
    url: str
    model: str = "gemma-4-E4B-it"  # a label; llama-server answers with whatever model it loaded
    max_tokens: int = 100  # ceiling per reply; narration prompts set their own budget (100) under it
    temperature: float = 0.7
    timeout: float = 120.0


@dataclass
class Server:
    """How the launcher (`python -m lorebook.wizard`) starts llama-server. The companion itself only
    talks to the [text] and [vision] URLs; these keys are for starting the server for you."""
    exe: str = ""  # path to llama-server(.exe); "" = start it yourself
    model: str = ""  # the .gguf model file
    mmproj: str = ""  # its vision projector .gguf; "" = no Inspect
    port: int = 8080
    ctx: int = 2048  # context size (-c); narration prompts are a few hundred tokens
    gpu_layers: int = 99  # -ngl; lower it if the GPU runs out of memory
    reasoning_off: bool = True  # pass --reasoning off (thinking models must not think; see D-25)
    extra_args: str = ""  # anything else to pass, as you would type it


SECTIONS = ("text", "vision", "server")


@dataclass
class Config:
    db_path: str = str(REPO / "data" / "lorebook.sqlite")
    bio_path: str = str(HOME / "bio.md")
    corner: str = "topleft"
    monitor: int = 1
    poll_hz: float = 10.0
    # llama.cpp `llama-server` endpoints (OpenAI-compatible). The default model, Gemma 4 E4B with its
    # --mmproj, answers both text and vision from one server on :8080 (see D-25); they can be two.
    text: Endpoint = field(default_factory=lambda: Endpoint("http://127.0.0.1:8080"))
    vision: Endpoint = field(default_factory=lambda: Endpoint("http://127.0.0.1:8080"))
    # Narration
    fallback_seconds: float = 6.0  # show the picked facts as plain text if no reply has started by then (0 = off)
    prewarm: bool = True  # narrate a new subzone in the background so /lore loc answers at once
    cache_size: int = 64  # narrations kept in memory, keyed by their prompt
    history_size: int = 10  # past narrations the recall hotkey steps back through
    tidbit_memory: int = 20  # a tidbit shown in the last this-many narrations is not picked again
    tidbits_seen_path: str = str(HOME / "tidbits_seen.json")  # "" keeps the seen list in memory only
    # Overlay
    narrative_seconds: float = 30.0  # stays this long after the text ends, unless locked (0 = until dismissed)
    overlay_style: str = "dark"  # dark (tooltip-style panel) | parchment
    overlay_width: int = 520
    overlay_anchor: str = "bottomcenter"  # bottomcenter | topcenter | topleft | topright | bottomleft | bottomright
    overlay_margin: int = -1  # px from the screen edge; -1 = clear the action bars (centre) or 24 (corners)
    font_size: int = 16
    font_title: str = ""  # a .ttf/.otf path or an installed family; "" = bundled Cinzel
    font_body: str = ""  # a .ttf/.otf path or an installed family; "" = bundled Alegreya
    # Global hotkeys (need the optional `pynput` package; see README)
    hotkey_lock: str = "<ctrl>+<alt>+l"
    hotkey_dismiss: str = "<ctrl>+<alt>+d"
    hotkey_recall: str = "<ctrl>+<alt>+r"  # show the last narration; press again to step further back
    hotkey_quests: str = "<ctrl>+<alt>+q"
    hotkey_bio: str = "<ctrl>+<alt>+b"
    location_radius: float = 6.0  # map-% radius for "nearby quest objectives"
    auto_location_cooldown: float = 90.0  # seconds between automatic Location narrations
    save_screenshots: bool = False
    server: Server = field(default_factory=Server)


def config_path(path: str | Path | None = None) -> Path:
    return Path(path) if path else HOME / "config.toml"


def load(path: str | Path | None = None) -> Config:
    path = config_path(path)
    cfg = Config()
    if not path.exists():
        return cfg
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    for f in fields(Config):
        if f.name not in data:
            continue
        if f.name in SECTIONS:
            ep = getattr(cfg, f.name)
            for k, v in data[f.name].items():
                if hasattr(ep, k):
                    setattr(ep, k, type(getattr(ep, k))(v))
        else:
            setattr(cfg, f.name, type(getattr(cfg, f.name))(data[f.name]))
    return cfg


def _toml_value(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    return '"' + str(v).replace("\\", "\\\\").replace('"', '\\"') + '"'


def dumps(cfg: Config) -> str:
    lines = ["# WoW Lorebook companion settings", ""]
    data = asdict(cfg)
    for k, v in data.items():
        if not isinstance(v, dict):
            lines.append(f"{k} = {_toml_value(v)}")
    for section in SECTIONS:
        lines += ["", f"[{section}]"] + [f"{k} = {_toml_value(v)}" for k, v in data[section].items()]
    return "\n".join(lines) + "\n"


def save(cfg: Config, path: str | Path | None = None) -> Path:
    """Write the whole config, keeping the previous file as config.toml.bak."""
    path = config_path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.with_name(path.name + ".bak").write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
    path.write_text(dumps(cfg), encoding="utf-8")
    return path
