#!/usr/bin/env python3
"""Cut the slice of Questie data that the resolution fixtures need.

    python scripts/make_fixture_slice.py

Reads data/build/zones.json and npc.jsonl (from scripts/fetch_sources.sh) and writes
companion/tests/fixtures/world_slice/: every zone in data/seed/coverage.json with its subzones, every
other area that shares a name with a fixture subzone (to test name clashes), and the fixture NPCs.
The slice is derived from QuestieDB data (GPL-3.0); see companion/tests/fixtures/README.md.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "companion" / "tests" / "fixtures"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--build-dir", type=Path, default=ROOT / "data" / "build")
    ap.add_argument("--coverage", type=Path, default=ROOT / "data" / "seed" / "coverage.json")
    ap.add_argument("--states", type=Path, default=FIXTURES / "game_states.json")
    ap.add_argument("--out", type=Path, default=FIXTURES / "world_slice")
    args = ap.parse_args()
    if not (args.build_dir / "zones.json").exists():
        print(f"Missing {args.build_dir}/zones.json. Run scripts/fetch_sources.sh first.", file=sys.stderr)
        return 2

    zones = json.loads((args.build_dir / "zones.json").read_text(encoding="utf-8"))
    coverage = json.loads(args.coverage.read_text(encoding="utf-8"))
    cases = json.loads(args.states.read_text(encoding="utf-8"))["cases"]
    zone_names = {z["name"] for z in coverage["zones"]}
    sub_names = {c["subzone"] for c in cases if c.get("subzone")}
    parents = {**zones["subZoneToParentZone"], **zones.get("subZoneToParentZoneOverride", {})}
    inst_to_area = zones["instanceIdToAreaId"]

    keep: set[str] = set()
    for group, names in zones["zoneLookup"].items():
        for area, name in names.items():
            if name in zone_names or name in sub_names:
                keep.add(area)
    top = set(keep)
    keep_groups = {g for g, a in inst_to_area.items() if str(a) in top}
    for group, names in zones["zoneLookup"].items():
        for area in names:
            if str(parents.get(area)) in top or group in keep_groups:
                keep.add(area)

    def by_key(d: dict) -> dict:
        return {k: v for k, v in d.items() if k in keep}

    out = {
        "zoneLookup": {g: by_key(n) for g, n in zones["zoneLookup"].items() if by_key(n)},
        "areaIdToUiMapId": by_key(zones["areaIdToUiMapId"]),
        "areaIdToUiMapIdOverride": by_key(zones.get("areaIdToUiMapIdOverride", {})),
        "subZoneToParentZone": by_key(zones["subZoneToParentZone"]),
        "subZoneToParentZoneOverride": by_key(zones.get("subZoneToParentZoneOverride", {})),
        "instanceIdToAreaId": {g: a for g, a in inst_to_area.items() if str(a) in keep},
    }
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "zones.json").write_text(json.dumps(out, indent=0, sort_keys=True) + "\n", encoding="utf-8")

    npc_ids = {c["npc_id"] for c in cases if c.get("npc_id")}
    rows = [line for line in (args.build_dir / "npc.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip() and json.loads(line)["id"] in npc_ids]
    (args.out / "npc.jsonl").write_text("\n".join(sorted(rows)) + "\n", encoding="utf-8")
    for name in ("quest.jsonl", "item.jsonl", "object.jsonl"):
        (args.out / name).write_text("", encoding="utf-8")
    areas = sum(len(n) for n in out["zoneLookup"].values())
    print(f"wrote {args.out}: {areas} areas, {len(rows)} of {len(npc_ids)} NPCs")
    return 0 if len(rows) == len(npc_ids) else 1


if __name__ == "__main__":
    sys.exit(main())
