"""Fact cards at query time: the authored card for an entity, or one built from Questie data and the
first lines of its wiki summary when no card was written. Everything here is deterministic, so the
same game state always yields the same facts (and the same prompt, which makes caching work)."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from .db import LoreDB

FACTION = {"Alliance": "friendly to the Alliance", "Horde": "friendly to the Horde",
           "Alliance and Horde": "friendly to both factions", "Hostile": "hostile to travellers"}
RANK = {1: "elite", 2: "rare elite", 3: "boss", 4: "rare"}
_SENT = re.compile(r"(?<=[.!?])\s+")


@dataclass
class Card:
    name: str
    identity: str
    facts: list[str] = field(default_factory=list)
    mood: list[str] = field(default_factory=list)
    people: list[str] = field(default_factory=list)
    hook: str = ""
    sources: list[str] = field(default_factory=list)
    origin: str = "authored"  # authored | template


def sentences(text: str, n: int) -> list[str]:
    """The first n sentences of a text, skipping wiki leftovers such as '- For the ..., see ...'."""
    out = []
    for line in (text or "").splitlines():
        line = line.strip()
        if not line or line.startswith(("-", "•", "*")) or len(line) < 25:
            continue
        for s in _SENT.split(line):
            s = s.strip()
            if len(s) >= 20 and s[-1] in ".!?":
                out.append(s)
                if len(out) >= n:
                    return out
    return out


def _from_db(c: dict) -> Card:
    return Card(c["name"], c["identity"], c["facts"], c["mood"], c["people"], c["hook"], c["sources"], c["origin"])


def place_card(db: LoreDB, area_id: int | None, name: str, types: tuple[str, ...], parent: str = "") -> Card | None:
    """Card for a zone, dungeon or subzone. Without an authored card, the first two sentences of the
    place's lore entry stand in; with no lore at all there is no card."""
    if area_id is None:
        return None
    for t in types:
        c = db.card(t, area_id)
        if c:
            return _from_db(c)
    for t in types:
        hits = db.lore_for(t, area_id)
        if hits:
            h = hits[0]
            lines = sentences(h.full_text or h.summary, 3)
            if lines:
                ident = lines[0]
                return Card(name, ident, lines[1:], sources=[h.source_url], origin="template")
    return None


def npc_card(db: LoreDB, npc) -> Card:
    """Card for an NPC row: the authored card, or one built from its Questie record and lore."""
    c = db.card("npc", npc["npc_id"])
    if c:
        return _from_db(c)
    name = npc["name"] + (f" <{npc['subname']}>" if npc["subname"] else "")
    bits = []
    if npc["min_level"]:
        lvl = npc["min_level"] if npc["min_level"] == npc["max_level"] else f"{npc['min_level']}-{npc['max_level']}"
        bits.append(f"level {lvl}" + (f" {RANK[npc['rank']]}" if npc["rank"] in RANK else ""))
    if npc["faction"] in FACTION:
        bits.append(FACTION[npc["faction"]])
    identity = f"{name}, {', '.join(bits)}."
    facts, sources = [], []
    hits = db.lore_for("npc", npc["npc_id"])
    if hits:
        facts = sentences(hits[0].full_text or hits[0].summary, 2)
        sources = [hits[0].source_url]
    elif npc["lore_summary"]:
        facts = sentences(npc["lore_summary"], 2)
    return Card(npc["name"], identity, facts, sources=sources, origin="template")


def quest_line(q) -> str:
    """One line for a quest: its title and objectives (Questie data)."""
    objs = "; ".join(x.strip().rstrip(".") for x in (q["objectives"] or "").splitlines() if x.strip())
    if not objs:
        first = sentences(q["text"] or "", 1)
        objs = first[0].rstrip(".") if first else ""
    if len(objs) > 100:
        objs = objs[:100].rsplit(" ", 1)[0] + "…"
    return f"\"{q['title']}\"" + (f": {objs}" if objs else "")


def quotes(npc, n: int = 2, chars: int = 140) -> list[str]:
    out = []
    for q in json.loads(npc["quotes_json"] or "[]"):
        q = re.sub(r"<(?:class|race|name)>", "stranger", q).strip()
        if len(q) > 12 and not q.lower().startswith(("main article", "see also")):
            if len(q) > chars:
                first = _SENT.split(q)[0]
                q = first if len(first) <= chars else q[:chars].rsplit(" ", 1)[0] + "…"
            out.append(q)
        if len(out) >= n:
            break
    return out


_END = re.compile(r"[.!?…][\"'”’)\]]*")


def tidy(text: str) -> str:
    """Trim a reply cut off by the token cap back to its last whole sentence."""
    text = text.strip()
    if not text or _END.fullmatch(text[-1]) or text[-1] in "\"'”’)]" and _END.search(text[-3:]):
        return text
    ends = list(_END.finditer(text))
    if ends and ends[-1].end() >= len(text) // 3:
        return text[:ends[-1].end()]
    return text
