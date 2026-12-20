#!/usr/bin/env python3
"""Reproducible lore database build.

    scripts/fetch_sources.sh                       # once: pinned Questie/QuestieDB + JSON export
    python scripts/build_db.py                     # Questie data + zones + seed lore + fact cards + lore library
    python scripts/build_db.py --scrape            # also scrape every zone in data/seed/coverage.json
    python scripts/build_db.py --scrape --sets test
    python scripts/build_db.py --scrape --zones "Redridge Mountains" "Elwynn Forest"
    python scripts/build_db.py --scrape --local    # also Blizzard's game text (your own machine only)

Output: data/lorebook.sqlite (rebuilt from scratch each run). Without --local it is a public build:
no quest log text, no NPC speech, tidbits from the wiki only; the build fails if any game text got
in (docs/tidbits.md).
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "companion"))

from lorebook.db import connect  # noqa: E402
from lorebook.ingest.cards import ingest_cards  # noqa: E402
from lorebook.ingest.coverage import add_extra_subzones, load_coverage  # noqa: E402
from lorebook.ingest.questie import ingest_entities, ingest_zones  # noqa: E402
from lorebook.ingest.seed import ingest_seed  # noqa: E402
from lorebook.ingest import tidbits  # noqa: E402
from lorebook.ingest.library import index_hover_names, load_library  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--build-dir", type=Path, default=ROOT / "data" / "build")
    ap.add_argument("--seed", type=Path, default=ROOT / "data" / "seed" / "lore_seed.json")
    ap.add_argument("--cards", type=Path, default=ROOT / "data" / "seed" / "fact_cards.json")
    ap.add_argument("--out", type=Path, default=ROOT / "data" / "lorebook.sqlite")
    ap.add_argument("--scrape", action="store_true", help="fetch lore pages from the wiki")
    ap.add_argument("--coverage", type=Path, default=ROOT / "data" / "seed" / "coverage.json",
                    help="zone list: zones to scrape and subzones Questie lacks")
    ap.add_argument("--sets", nargs="+", help="scrape only zones in these sets of the coverage list")
    ap.add_argument("--zones", nargs="+", help="scrape these zones instead of the coverage list")
    ap.add_argument("--max-npcs", type=int, help="NPC pages per zone (default: from the coverage list)")
    ap.add_argument("--wiki-base", default="https://warcraft.wiki.gg")
    ap.add_argument("--cache", type=Path, default=ROOT / "data" / "wiki-cache")
    ap.add_argument("--wiki-mode", choices=["html", "api"], default="html",
                    help="html: article pages (allowed by warcraft.wiki.gg robots.txt); api: MediaWiki API")
    ap.add_argument("--delay", type=float, default=1.5, help="seconds between wiki requests")
    ap.add_argument("--lore", type=Path, default=ROOT / "data" / "lore", help="the lore library (docs/lore-library.md)")
    ap.add_argument("--tidbits", type=Path, default=ROOT / "data" / "seed" / "tidbits.json")
    ap.add_argument("--local-tidbits", type=Path, default=ROOT / "data" / "local" / "tidbits.json",
                    help="with --local: hand-written tidbits drawn from game text, kept out of git (optional)")
    ap.add_argument("--local", action="store_true",
                    help="local build: add tidbits from Blizzard's game text (never publish the result)")
    ap.add_argument("--dump-dir", type=Path, default=ROOT / ".sources" / "classic-db",
                    help="where --local keeps the pinned cmangos/classic-db dump")
    ap.add_argument("--dump", type=Path, help="with --local: read this classic-db dump instead of the pinned one")
    args = ap.parse_args()

    if not (args.build_dir / "quest.jsonl").exists():
        print(f"Missing {args.build_dir}/quest.jsonl. Run scripts/fetch_sources.sh first.", file=sys.stderr)
        return 2
    tmp = args.out.with_suffix(".tmp")
    for p in (tmp, Path(str(tmp) + "-wal"), Path(str(tmp) + "-shm")):
        p.unlink(missing_ok=True)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    conn = connect(tmp)
    print(f"zones: {ingest_zones(conn, args.build_dir / 'zones.json')}")
    print(f"entities: {ingest_entities(conn, args.build_dir, game_text=args.local)}")
    cov = load_coverage(args.coverage, args.sets)
    zones = args.zones or cov.zones
    added, missing = add_extra_subzones(conn, cov.extra_subzones)
    print(f"extra subzones: {added}" + (f", unknown zones: {missing}" if missing else ""))
    loaded, unresolved = ingest_seed(conn, args.seed)
    print(f"seed lore: {loaded} entries" + (f", unresolved: {unresolved}" if unresolved else ""))

    rpg_rows: list[dict] = []
    if args.scrape:
        from lorebook.ingest.wiki import WikiClient, build_targets, store_pages
        client = WikiClient(args.wiki_base, delay=args.delay, cache_dir=args.cache, mode=args.wiki_mode)
        targets = build_targets(conn, zones, args.max_npcs or cov.max_npcs)
        print(f"wiki: {len(targets)} target pages for {len(zones)} zones")
        pages = client.fetch((t.page_title for t in targets), progress=print)
        print(f"wiki: stored {store_pages(conn, targets, pages, quotes=args.local)} entries ({len(pages)} pages found)")
        rpg_rows = tidbits.rpg_tidbits(targets, pages)
        from lorebook.ingest.seed import drop_seed_where_scraped
        print(f"seed lore replaced by wiki pages: {drop_seed_where_scraped(conn)}")

    cards, unmatched = ingest_cards(conn, args.cards)
    print(f"fact cards: {cards} rows" + (f", unmatched: {unmatched}" if unmatched else ""))

    lib = load_library(conn, args.lore)
    print(f"lore library: {lib.entities} entities, {lib.snippets} snippets, {lib.npcs} NPCs, {lib.names} names"
          f" ({', '.join(lib.zones) or 'no zones'})")
    for w in lib.warnings:
        print(f"  warning: {w}")
    if lib.problems:
        print("lore library problems:\n  " + "\n  ".join(lib.problems), file=sys.stderr)
        return 1
    print(f"hover names: {index_hover_names(conn)}")

    seed_tidbits = tidbits.load_seed(args.tidbits)
    written, _, unresolved = tidbits.ingest(conn, seed_tidbits + rpg_rows, local=False)
    dropped = tidbits.drop_unmatched_wiki(conn)
    print(f"tidbits: {written - dropped} from the wiki"
          + (f", unresolved: {unresolved}" if unresolved else ""))
    if args.local:
        added = tidbits.add_game_text(conn, tidbits.load_local_seed(args.local_tidbits), args.dump_dir, args.dump)
        print(f"game text (local build): {added}")
    else:
        print("public build: no quest log text, NPC speech or game-text tidbits")
    tidbits.set_mode(conn, local=args.local)

    meta = {"built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "client": "World of Warcraft: Forever (interface 16001)",
            "questie_source": "QuestieDB tools/export-forever.lua --include-authored",
            "scraped": json.dumps(zones if args.scrape else [])}
    manifest = args.build_dir / "sources.json"
    if manifest.exists():
        meta["sources"] = manifest.read_text(encoding="utf-8")
    conn.executemany("INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)", list(meta.items()))
    conn.commit()
    conn.execute("INSERT INTO lore_fts(lore_fts) VALUES ('optimize')")
    conn.commit()
    conn.execute("PRAGMA journal_mode = DELETE")
    conn.execute("VACUUM")
    conn.close()
    tmp.replace(args.out)
    print(f"wrote {args.out} ({args.out.stat().st_size / 1e6:.1f} MB) in {time.time() - t0:.1f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
