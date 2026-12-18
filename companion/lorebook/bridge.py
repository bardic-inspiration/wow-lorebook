"""Console debug tool: read the addon's signal live and print decoded game state.

    python -m lorebook.bridge            # finds the compass or strip anywhere on monitor 1
    python -m lorebook.bridge --info     # also where it is, the greys as read, and the colour margin
    python -m lorebook.bridge --save signal.png   # save what the reader sees, once found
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
    ap.add_argument("--corner", default="topleft", help="where to look first (it searches the monitor anyway)")
    ap.add_argument("--info", action="store_true", help="print signal diagnostics when they change")
    ap.add_argument("--save", metavar="PNG", help="save the reader's view of the signal once, then carry on")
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
    print(f"Looking for the signal on monitor {args.monitor} at {args.hz} Hz. Ctrl+C to stop.")
    last: GameState | None = None
    last_err = None
    last_info = None
    saved = False
    while True:
        state = reader.read()
        if state is None:
            if reader.last_error != last_err:
                print(f"[no frame] {reader.last_error}")
                last_err = reader.last_error
        else:
            last_err = None
            info = reader.info
            if args.info and info is not None:
                key = (info.layout, info.cell, info.x, info.y, info.levels, round(info.margin, 1))
                if key != last_info:
                    print(f"[signal] {info.describe()}")
                    last_info = key
            if args.save and not saved:
                from PIL import Image

                Image.fromarray(reader.snapshot()).save(args.save)
                print(f"[signal] saved the reader's view to {args.save}")
                saved = True
            if last is not None and not state.same_trigger(last) and state.mode != Mode.IDLE:
                print(f">>> TRIGGER {state.mode.name}")
            if state != last:
                print(describe(state))
            last = state
        time.sleep(1 / args.hz)


if __name__ == "__main__":
    main()
