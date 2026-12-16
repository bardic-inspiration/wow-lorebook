"""Picking one tidbit for a narration (see SPEC.md "Narration", docs/tidbits.md "Narration").

Deterministic: the same game state and the same seen list give the same pick, so prompts stay
cacheable. A tidbit counts as seen only once its narration is shown, not when a prompt is built,
so a background (prewarm) narration and the request that follows it pick the same one.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from .db import LoreDB

ERAS = ("classic", "rpg")


@dataclass
class Tidbit:
    id: str
    text: str
    obscurity: int
    era: str
    source_url: str
    context: str = ""
    quote: bool = False
    level: str = "place"  # npc | place

    def line(self, voice: str) -> str:
        """The tidbit as one line of a prompt. voice: narrator | character."""
        if self.quote:
            said = f'"{self.text}"'
            if voice == "character" and self.level == "npc":
                return f"Something you have said before (you may echo it, in a few words): {said}"
            return (f"A deep cut, from {self.context}: {said} "
                    "(retell it in a few words of your own; add nothing)")
        if self.era == "rpg":
            return f"A tale travellers tell (work it in as hearsay, in a few words; add nothing): {self.text}"
        return f"A deep cut (work it into one sentence; you may reword it but add nothing): {self.text}"

    def plain(self) -> str:
        return f'"{self.text}" ({self.context})' if self.quote and self.context else self.text


class SeenList:
    """The tidbits shown lately, newest last, kept in a small JSON file (or only in memory)."""

    def __init__(self, path: str | Path | None = None, memory: int = 20, keep: int = 200):
        self.path = Path(path) if path else None
        self.memory = memory
        self.keep = keep
        self.ids: list[str] = []
        if self.path and self.path.exists():
            try:
                self.ids = [str(x) for x in json.loads(self.path.read_text(encoding="utf-8"))][-keep:]
            except (ValueError, OSError):
                self.ids = []

    def recent(self) -> set[str]:
        return set(self.ids[-self.memory:]) if self.memory > 0 else set()

    def age(self, tid: str) -> int:
        """How many showings ago a tidbit was last seen; a large number when never."""
        for i, x in enumerate(reversed(self.ids)):
            if x == tid:
                return i
        return 1_000_000

    def mark(self, tid: str) -> None:
        if not tid:
            return
        self.ids = [x for x in self.ids if x != tid] + [tid]
        self.ids = self.ids[-self.keep:]
        if self.path:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self.path.write_text(json.dumps(self.ids), encoding="utf-8")
            except OSError:
                pass


def pick(db: LoreDB, levels: Iterable[tuple[str, tuple[str, ...], str | int | None]],
         active_quests: Iterable[int] = (), seen: SeenList | None = None) -> Tidbit | None:
    """One tidbit for the entities in `levels` ((level, entity types, key), most specific first):

    1. collect their tidbits; 2. drop eras not narrated, and tidbits from a quest the player has
    open (they can read that text now); 3. drop tidbits seen in the last `seen.memory` narrations;
    4. take the highest obscurity, then the one seen least recently, then the most specific level,
    then the lowest ID."""
    active = set(active_quests)
    recent = seen.recent() if seen else set()
    cands = []
    for rank, (level, types, key) in enumerate(levels):
        if key is None:
            continue
        for t in db.tidbits(types, key):
            if t["era"] not in ERAS or (t["source_quest_id"] and t["source_quest_id"] in active):
                continue
            if t["id"] in recent:
                continue
            age = seen.age(t["id"]) if seen else 1_000_000
            cands.append(((-t["obscurity"], -age, rank, t["id"]), level, t))
    if not cands:
        return None
    _, level, t = min(cands, key=lambda c: c[0])
    return Tidbit(t["id"], t["text"], t["obscurity"], t["era"], t["source_url"], t["context"] or "",
                  bool(t["quote"]), level)
