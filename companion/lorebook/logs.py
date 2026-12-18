"""Log files for the launcher, llama-server and the companion, in ~/.wow-lorebook/logs/.

Each run starts a fresh `<name>.log` and keeps the previous `KEEP` runs as `<name>.1.log`,
`<name>.2.log` and so on, so the log of the run that went wrong is still there after a restart."""
from __future__ import annotations

from pathlib import Path

from . import config as cfgmod

KEEP = 3


def logs_dir() -> Path:
    return cfgmod.HOME / "logs"


def fresh_log(name: str, folder: Path | None = None) -> Path:
    """Rotate `<name>.log` and its older copies, and return the path for a new log."""
    folder = folder or logs_dir()
    folder.mkdir(parents=True, exist_ok=True)
    oldest = folder / f"{name}.{KEEP}.log"
    if oldest.exists():
        oldest.unlink()
    for i in range(KEEP - 1, 0, -1):
        src = folder / f"{name}.{i}.log"
        if src.exists():
            src.replace(folder / f"{name}.{i + 1}.log")
    current = folder / f"{name}.log"
    if current.exists():
        current.replace(folder / f"{name}.1.log")
    return current


def tail(path: Path, lines: int = 25) -> str:
    """The last `lines` lines of a text file ("" if it is missing)."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    return "\n".join(text.splitlines()[-lines:])
