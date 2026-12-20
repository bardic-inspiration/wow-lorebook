"""Time the companion: the library narrations (no model) and the inspect query against a running
llama-server, per mode.

    python -m lorebook.bench --label gemma4-e4b               # the default: one server on :8080
    python -m lorebook.bench --label lfm-2b --url http://127.0.0.1:8080 --vision-url http://127.0.0.1:8080
    python -m lorebook.bench --modes named look --runs 5 --json bench-2b.json
    python -m lorebook.bench --warm                           # also time queries llama-server has seen

location and npc time the library lookups for the demo states (Nesingwary's Expedition, Hemet
Nesingwary); they need no server. named times the inspect query for a hovered name the library
doesn't file (text only); look times it for scenery with no tooltip (two screenshot crops, the
vision model). Cold runs turn llama-server's prompt cache off; --warm adds runs with it on. Run it
with the game open to see what Inspect costs while you play; it prints GPU memory too when
nvidia-smi is available."""
from __future__ import annotations

import argparse
import json
import shutil
import statistics
import subprocess
import sys
import time

from . import config as cfgmod
from . import inspectq
from .capture import inspect_crops
from .context import Narrator, resolve_place
from .db import LoreDB
from .demo import demo_state
from .library import Library
from .llm import ChatClient, LLMError

MODES = ("location", "npc", "named", "look")
NAMED = "Ancient Sapling"  # an NPC name in Stranglethorn the library doesn't file


def library_times(db: LoreDB, mode: str, runs: int) -> dict:
    lib = Library.from_conn(db.conn)
    _, st, _ = demo_state(mode)
    times, text = [], ""
    for _ in range(max(1, runs)):
        t0 = time.perf_counter()
        n = Narrator(db, lib).location(st) if mode == "location" else Narrator(db, lib).npc(st)
        times.append(time.perf_counter() - t0)
        text = n.text
    return {"total_s": round(statistics.median(times), 4), "words": len(text.split()), "text": text}


def queries(db: LoreDB, modes: list[str]):
    """(mode, messages, uses vision, candidates) for the inspect query."""
    lib = Library.from_conn(db.conn)
    for m in modes:
        if m not in ("named", "look"):
            continue
        _, st, shot = demo_state("look")
        place = resolve_place(db, st)
        cands = lib.candidates(place)
        if m == "named":
            yield m, inspectq.messages(place.label, NAMED, cands), False, cands
        else:
            tight, wide = inspect_crops(shot, st)
            yield m, inspectq.messages(place.label, "", cands, tight, wide), True, cands


def run_once(client: ChatClient, messages: list[dict], max_tokens: int | None = None, warm: bool = False,
             **overrides) -> dict:
    t0 = time.perf_counter()
    first = None
    out = []
    # Cold: cache_prompt=false, so llama-server reads the whole prompt again, as for a new place.
    for tok in client.stream(messages, max_tokens=max_tokens, cache_prompt=warm, **overrides):
        if first is None:
            first = time.perf_counter() - t0
        out.append(tok)
    total = time.perf_counter() - t0
    text = "".join(out)
    t = client.last_stats.get("timings", {})
    u = client.last_stats.get("usage", {})
    n = t.get("predicted_n") or u.get("completion_tokens") or len(out)
    return {"first_token_s": round(first if first is not None else total, 3), "total_s": round(total, 3),
            "tokens": n, "prompt_tokens": t.get("prompt_n") or u.get("prompt_tokens"),
            "tokens_per_s": round(t["predicted_per_second"], 1) if t.get("predicted_per_second") else
            round(n / max(total - (first or 0), 1e-6), 1),
            "words": len(text.split()), "text": text.strip()}


def gpu_memory() -> str:
    if not shutil.which("nvidia-smi"):
        return ""
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.used,memory.total", "--format=csv,noheader"],
                             capture_output=True, text=True, timeout=5).stdout.strip()
    except Exception:
        return ""
    return out


def main(argv: list[str] | None = None) -> int:
    cfg = cfgmod.load()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default=cfg.text.url, help=f"text llama-server (default {cfg.text.url})")
    ap.add_argument("--vision-url", default=cfg.vision.url, help=f"vision llama-server (default {cfg.vision.url})")
    ap.add_argument("--db", default=cfg.db_path)
    ap.add_argument("--modes", nargs="+", choices=MODES, default=list(MODES))
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--warm", action="store_true", help="also time each query with llama-server's prompt cache on")
    ap.add_argument("--label", default="", help="name for this model in the output, e.g. gemma4-e4b")
    ap.add_argument("--json", help="also write the results to this file")
    ap.add_argument("--quiet", action="store_true", help="don't print the sample replies")
    args = ap.parse_args(argv)

    db = LoreDB(args.db)
    text = ChatClient(cfgmod.Endpoint(args.url, max_tokens=inspectq.REPLY_TOKENS, temperature=0.1))
    vision = ChatClient(cfgmod.Endpoint(args.vision_url, max_tokens=inspectq.REPLY_TOKENS, temperature=0.1))
    label = args.label or args.url
    gpu = gpu_memory()
    print(f"bench {label}: {args.runs} runs per mode" + (f"\nGPU: {gpu}" if gpu else ""))
    results = {"label": label, "url": args.url, "gpu": gpu, "modes": {}}
    print(f"{'mode':<12} {'first token':>11} {'total':>8} {'tokens':>6} {'tok/s':>6} {'prompt tok':>10}")
    for mode in args.modes:
        if mode in ("location", "npc"):
            row = library_times(db, mode, args.runs)
            results["modes"][mode] = row
            print(f"{mode:<12} {'-':>11} {row['total_s'] * 1000:>6.1f}ms {'-':>6} {'-':>6} {'(no model)':>10}")
    for mode, msgs, uses_vision, cands in queries(db, args.modes):
        client = vision if uses_vision else text
        fmt = inspectq.response_format(cands)
        sets = [(mode, False)] + ([(f"{mode}+warm", True)] if args.warm else [])
        for name, warm in sets:
            runs = []
            try:
                if warm:
                    run_once(client, msgs, inspectq.REPLY_TOKENS, warm=True, response_format=fmt)
                for _ in range(max(1, args.runs)):
                    runs.append(run_once(client, msgs, inspectq.REPLY_TOKENS, warm=warm, response_format=fmt))
            except LLMError as exc:
                print(f"{name:<12} failed: {exc}")
            if not runs:
                continue

            def med(k: str, runs=runs) -> float:
                return statistics.median(r[k] for r in runs)

            row = {k: med(k) for k in ("first_token_s", "total_s", "tokens", "tokens_per_s")}
            row["prompt_tokens"] = runs[0]["prompt_tokens"]
            row["text"] = runs[0]["text"]
            row["query"] = inspectq.parse(runs[0]["text"], cands).__dict__
            results["modes"][name] = row
            print(f"{name:<12} {row['first_token_s']:>10.2f}s {row['total_s']:>7.2f}s {row['tokens']:>6.0f} "
                  f"{row['tokens_per_s']:>6.1f} {str(row['prompt_tokens'] or '?'):>10}")
    if not args.quiet:
        for mode, row in results["modes"].items():
            if not mode.endswith("+warm"):
                print(f"\n[{mode}] {row['text']}")
    after = gpu_memory()
    if after and after != gpu:
        print(f"\nGPU after: {after}")
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(results, f, indent=2, default=list)
        print(f"\nwrote {args.json}")
    return 0 if results["modes"] else 1


if __name__ == "__main__":
    sys.exit(main())
