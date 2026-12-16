#!/usr/bin/env python3
"""Add Blizzard's game text to a lore database on your own machine (a local build).

    python scripts/local_tidbits.py                      # data/lorebook.sqlite, in place
    python scripts/local_tidbits.py --db path/to/lorebook.sqlite

Takes a public database (the release asset, or one from scripts/build_db.py) and adds what public
builds leave out, from the pinned cmangos/classic-db dump: tidbits quoted from quest completion
text, books, letters and NPC gossip; the quest log's objective text; NPC speech for NPC chat. Also
adds the hand-written tidbits drawn from game text in data/local/tidbits.json, if you have it. The
dump (13 MB) is downloaded once into .sources/classic-db/ and checked against its SHA-256. The
result is marked as a local build: keep it to yourself, don't publish it. See docs/tidbits.md.
"""
from __future__ import annotations

import argparse
import shutil
import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "companion"))

from lorebook.ingest import tidbits  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", type=Path, default=ROOT / "data" / "lorebook.sqlite")
    ap.add_argument("--out", type=Path, help="write a copy here instead of changing --db in place")
    ap.add_argument("--seed", type=Path, default=ROOT / "data" / "local" / "tidbits.json",
                    help="hand-written tidbits drawn from game text, kept out of git (optional)")
    ap.add_argument("--dump-dir", type=Path, default=ROOT / ".sources" / "classic-db")
    ap.add_argument("--dump", type=Path, help="read this classic-db dump instead of the pinned one")
    args = ap.parse_args()
    if not args.db.exists():
        print(f"Missing {args.db}. Download lorebook.sqlite from the GitHub release or run scripts/build_db.py.",
              file=sys.stderr)
        return 2
    t0 = time.time()
    target = args.out or args.db
    if args.out:
        shutil.copyfile(args.db, args.out)
    conn = sqlite3.connect(target)
    conn.row_factory = sqlite3.Row
    added = tidbits.add_game_text(conn, tidbits.load_local_seed(args.seed), args.dump_dir, args.dump)
    tidbits.set_mode(conn, local=True)
    conn.execute("VACUUM")
    conn.close()
    print("added: " + ", ".join(f"{n} {k}" for k, n in added.items()))
    print(f"wrote {target} (local build) in {time.time() - t0:.1f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
