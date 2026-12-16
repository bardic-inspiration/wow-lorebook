"""Time the narrator against a running llama-server: first token, total time and speed per mode.

    python -m lorebook.bench --label 2B                       # text server on :8080
    python -m lorebook.bench --label 4B --url http://127.0.0.1:8080 --vision-url http://127.0.0.1:8080
    python -m lorebook.bench --modes location npc --runs 5 --json bench-2b.json

Prompts are the real ones the companion sends for the demo states (Lakeshire, Magistrate Solomon,
an Inspect of a test image), built from the lore database. Run it with the game open to see what
the narrator costs while you play; it prints GPU memory too when nvidia-smi is available."""
from __future__ import annotations

import argparse
import json
import shutil
import statistics
import subprocess
import sys
import time
from dataclasses import replace

from . import config as cfgmod
from .capture import inspect_crops
from .context import ContextBuilder
from .db import LoreDB
from .demo import demo_state
from .facts import tidy
from .llm import ChatClient, LLMError

MODES = ("location", "npc", "npc-greet", "inspect")


def prompts(db: LoreDB, bio: str, modes: list[str]):
    b = ContextBuilder(db, bio)
    for m in modes:
        if m == "location":
            _, st, _ = demo_state("location")
            yield m, b.location(st)
        elif m == "npc":
            _, st, _ = demo_state("npc")
            yield m, b.npc(st, "What troubles Lakeshire?")
        elif m == "npc-greet":
            _, st, _ = demo_state("npc")
            yield m, b.npc(replace(st, npc_id=382), "")
        elif m == "inspect":
            _, st, shot = demo_state("inspect")
            tight, wide = inspect_crops(shot, st)
            yield m, b.inspect(st, tight, wide)


def run_once(client: ChatClient, messages: list[dict]) -> dict:
    t0 = time.perf_counter()
    first = None
    out = []
    # cache_prompt=false: every narration in play has a new prompt, so don't let llama-server reuse this one.
    for tok in client.stream(messages, cache_prompt=False):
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
            "words": len(tidy(text).split()), "text": tidy(text)}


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
    ap.add_argument("--max-tokens", type=int, default=cfg.text.max_tokens)
    ap.add_argument("--label", default="", help="name for this model in the output, e.g. 2B")
    ap.add_argument("--json", help="also write the results to this file")
    ap.add_argument("--quiet", action="store_true", help="don't print the sample replies")
    args = ap.parse_args(argv)

    db = LoreDB(args.db)
    text = ChatClient(cfgmod.Endpoint(args.url, max_tokens=args.max_tokens, temperature=cfg.text.temperature))
    vision = ChatClient(cfgmod.Endpoint(args.vision_url, max_tokens=args.max_tokens,
                                        temperature=cfg.vision.temperature))
    label = args.label or args.url
    gpu = gpu_memory()
    print(f"bench {label}: {args.runs} runs per mode, max_tokens {args.max_tokens}" + (f"\nGPU: {gpu}" if gpu else ""))
    results = {"label": label, "url": args.url, "max_tokens": args.max_tokens, "gpu": gpu, "modes": {}}
    print(f"{'mode':<10} {'first token':>11} {'total':>7} {'tokens':>6} {'tok/s':>6} {'words':>5} {'prompt tok':>10}")
    for mode, p in prompts(db, "", args.modes):
        if p.note:
            print(f"{mode:<10} skipped: {p.note}")
            continue
        client = vision if p.vision else text
        runs = []
        for _ in range(max(1, args.runs)):
            try:
                runs.append(run_once(client, p.messages))
            except LLMError as exc:
                print(f"{mode:<10} failed: {exc}")
                break
        if not runs:
            continue

        def med(k: str) -> float:
            return statistics.median(r[k] for r in runs)

        row = {k: med(k) for k in ("first_token_s", "total_s", "tokens", "tokens_per_s", "words")}
        row["prompt_tokens"] = runs[0]["prompt_tokens"]
        row["runs"] = runs
        results["modes"][mode] = row
        print(f"{mode:<10} {row['first_token_s']:>10.2f}s {row['total_s']:>6.2f}s {row['tokens']:>6.0f} "
              f"{row['tokens_per_s']:>6.1f} {row['words']:>5.0f} {str(row['prompt_tokens'] or '?'):>10}")
    if not args.quiet:
        for mode, row in results["modes"].items():
            print(f"\n[{mode}] {row['runs'][0]['text']}")
    after = gpu_memory()
    if after and after != gpu:
        print(f"\nGPU after: {after}")
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(results, f, indent=2)
        print(f"\nwrote {args.json}")
    return 0 if results["modes"] else 1


if __name__ == "__main__":
    sys.exit(main())
