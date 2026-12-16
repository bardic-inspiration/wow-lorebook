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
    model: str = "local"
    max_tokens: int = 400
    temperature: float = 0.8
    timeout: float = 120.0


@dataclass
class Config:
    db_path: str = str(REPO / "data" / "lorebook.sqlite")
    bio_path: str = str(HOME / "bio.md")
    corner: str = "topleft"
    monitor: int = 1
    poll_hz: float = 10.0
    # llama.cpp `llama-server` endpoints (OpenAI-compatible). Text and vision can be one server
    # (a VLM with --mmproj answers both) or two.
    text: Endpoint = field(default_factory=lambda: Endpoint("http://127.0.0.1:8080"))
    vision: Endpoint = field(default_factory=lambda: Endpoint("http://127.0.0.1:8081", max_tokens=300))
    # Overlay
    narrative_seconds: float = 25.0  # auto-fade after the stream ends, unless locked
    overlay_width: int = 560
    overlay_anchor: str = "bottomright"  # topleft | topright | bottomleft | bottomright
    font_size: int = 15
    # Global hotkeys (need the optional `pynput` package; see README)
    hotkey_lock: str = "<ctrl>+<alt>+l"
    hotkey_dismiss: str = "<ctrl>+<alt>+d"
    hotkey_quests: str = "<ctrl>+<alt>+q"
    hotkey_bio: str = "<ctrl>+<alt>+b"
    location_radius: float = 6.0  # map-% radius for "nearby quest objectives"
    auto_location_cooldown: float = 90.0  # seconds between automatic Location narrations
    save_screenshots: bool = False


def load(path: str | Path | None = None) -> Config:
    path = Path(path) if path else HOME / "config.toml"
    cfg = Config()
    if not path.exists():
        return cfg
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    for f in fields(Config):
        if f.name not in data:
            continue
        if f.name in ("text", "vision"):
            ep: Endpoint = getattr(cfg, f.name)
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
    for section in ("text", "vision"):
        lines += ["", f"[{section}]"] + [f"{k} = {_toml_value(v)}" for k, v in data[section].items()]
    return "\n".join(lines) + "\n"
