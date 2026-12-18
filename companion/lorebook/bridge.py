"""Phase 1 console tool: read the strip live and print decoded game state.

    python -m lorebook.bridge --corner topleft
"""
from __future__ import annotations

import argparse
import time

from .protocol import GameState, Mode


def describe(state: GameState) -> str:
    pos = "n/a" if state.player_x is None else f"{state.player_x * 100:.1f},{state.player_y * 100:.1f}"
    flags = [n for n, on in (("instance", state.in_instance), ("combat", state.in_combat),
                             ("target-hidden", state.target_hidden)) if on]
    return (f"map={state.ui_map_id} inst={state.instance_id} pos={pos} subzone=0x{state.subzone_hash:08x} "
            f"npc={state.npc_id} cursor={state.cursor_x:.3f},{state.cursor_y:.3f} "
            f"quests={list(state.quests)} trigger={state.counter}/{state.mode.name} flags={flags}")


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--corner", default="topleft")
    ap.add_argument("--monitor", type=int, default=1)
    ap.add_argument("--hz", type=float, default=10.0)
    args = ap.parse_args(argv)

    from .capture import ScreenReader
    from .screens import MonitorError, check_monitor

    try:
        check_monitor(args.monitor)
    except MonitorError as exc:
        print(exc)
        return
    reader = ScreenReader(args.corner, args.monitor)
    print(f"Reading {args.corner} of monitor {args.monitor} at {args.hz} Hz. Ctrl+C to stop.")
    last: GameState | None = None
    last_err = None
    while True:
        state = reader.read()
        if state is None:
            if reader.last_error != last_err:
                print(f"[no frame] {reader.last_error}")
                last_err = reader.last_error
        else:
            last_err = None
            if last is not None and not state.same_trigger(last) and state.mode != Mode.IDLE:
                print(f">>> TRIGGER {state.mode.name}")
            if state != last:
                print(describe(state))
            last = state
        time.sleep(1 / args.hz)


if __name__ == "__main__":
    main()
