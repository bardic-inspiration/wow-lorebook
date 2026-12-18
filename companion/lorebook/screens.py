"""The monitors `mss` can see, and a plain-words check of the configured `monitor` number.

`mss` numbers monitors from 1 (0 is all of them together). Asking for a monitor that isn't there
used to crash the reader with an IndexError; `check_monitor` says what to do instead."""
from __future__ import annotations


class MonitorError(ValueError):
    pass


def list_monitors() -> list[dict]:
    """[{index, left, top, width, height}] for each monitor, numbered from 1. Raises on no display."""
    import mss  # lazily, so importing this needs no display

    with mss.mss() as sct:
        return [{"index": i, **{k: m[k] for k in ("left", "top", "width", "height")}}
                for i, m in enumerate(sct.monitors) if i > 0]


def check_monitor(index: int, monitors: list[dict] | None = None) -> dict:
    """The monitor numbered `index`, or MonitorError saying which numbers exist."""
    monitors = list_monitors() if monitors is None else monitors
    for m in monitors:
        if m["index"] == index:
            return m
    names = ", ".join(f"{m['index']} ({m['width']}x{m['height']})" for m in monitors) or "none"
    raise MonitorError(f"monitor {index} isn't there; this PC has monitor {names}. "
                       f"Set `monitor` in config.toml to one of those (the setup wizard does it for you).")
