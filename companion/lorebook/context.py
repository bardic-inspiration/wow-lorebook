"""Retrieval and prompt assembly for the three modes.

Location (text): where am I? Zone and subzone lore, nearby objectives of active quests, the bio.
NPC (text):      talk to the target. NPC record, lore and quotes, its quests, the player's line, the bio.
Inspect (VLM):   what is under the cursor? Zone/subzone lore plus a tight and a wide screenshot crop.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

import numpy as np

from . import bio as biomod
from .db import LoreDB, LoreHit
from .protocol import GameState, Mode

SYSTEM = (
    "You are the Lorebook, a narrator for a player in World of Warcraft: Forever, a Classic-era Azeroth "
    "(the time of the original game, before later expansions). Speak in second person to the player, "
    "in vivid but plain prose. Ground everything in the lore notes you are given; if the notes do not "
    "cover something, keep to what a traveller could see or hear and do not invent named characters, "
    "events or game mechanics. Never mention notes, databases, prompts or that you are an AI. "
    "Keep it short: {length}."
)

FACTION = {"A": "Alliance", "H": "Horde", "AH": "both factions"}
RANK = {1: "elite", 2: "rare elite", 3: "boss", 4: "rare"}


@dataclass
class Place:
    zone_area: int | None = None
    zone_name: str = ""
    subzone_area: int | None = None
    subzone_name: str = ""
    in_instance: bool = False

    @property
    def label(self) -> str:
        if self.subzone_name and self.subzone_name != self.zone_name:
            return f"{self.subzone_name}, {self.zone_name}" if self.zone_name else self.subzone_name
        return self.zone_name or "somewhere in Azeroth"


@dataclass
class Prompt:
    mode: Mode
    title: str
    messages: list[dict]
    vision: bool = False
    sources: list[str] = field(default_factory=list)
    note: str = ""  # shown instead of calling the model when set (e.g. target hidden)


def _clip(text: str, n: int) -> str:
    text = (text or "").strip()
    return text if len(text) <= n else text[:n].rsplit(" ", 1)[0] + "…"


def resolve_place(db: LoreDB, state: GameState) -> Place:
    p = Place(in_instance=state.in_instance)
    area = None
    if state.instance_id:
        area = db.area_for_instance(state.instance_id)
    if area is None and state.ui_map_id:
        area = db.area_for_ui_map(state.ui_map_id)
    if area is not None:
        z = db.zone(area)
        # a uiMap can resolve to a child area; climb to the top-level zone
        while z is not None and z["parent_area_id"] is not None and db.zone(z["parent_area_id"]) is not None:
            z = db.zone(z["parent_area_id"])
        if z is not None:
            p.zone_area, p.zone_name = z["area_id"], z["name"]
    sub = db.subzone_by_hash(state.subzone_hash, p.zone_area)
    if sub is not None:
        p.subzone_area, p.subzone_name = sub["area_id"], sub["name"]
        if p.zone_area is None and sub["parent_area_id"] is not None:
            parent = db.zone(sub["parent_area_id"])
            if parent is not None:
                p.zone_area, p.zone_name = parent["area_id"], parent["name"]
    return p


class ContextBuilder:
    def __init__(self, db: LoreDB, bio_text: str = "", radius: float = 6.0):
        self.db = db
        self.bio = biomod.for_prompt(bio_text)
        self.radius = radius

    # ---- pieces ----------------------------------------------------------------------------
    def _lore(self, hits: list[LoreHit], chars: int, sources: list[str], full: bool = True) -> str:
        out = []
        for h in hits:
            body = h.full_text if full and h.full_text else h.summary
            out.append(f"{h.title}: {_clip(body, chars)}")
            if h.source_url not in sources:
                sources.append(h.source_url)
        return "\n".join(out)

    def place_lore(self, place: Place, sources: list[str], sub_chars: int = 1600, zone_chars: int = 1200) -> str:
        parts = []
        if place.subzone_area is not None and place.subzone_area != place.zone_area:
            sub = self.db.lore_for("subzone", place.subzone_area)
            if sub:
                parts.append(self._lore(sub[:1], sub_chars, sources))
        if place.zone_area is not None:
            zone = self.db.lore_for("dungeon", place.zone_area) or self.db.lore_for("zone", place.zone_area)
            if zone:
                parts.append(self._lore(zone[:1], zone_chars if parts else zone_chars + sub_chars, sources))
        if not parts and place.label:
            hits = self.db.search(place.label, limit=2)
            if hits:
                parts.append(self._lore(hits, 800, sources))
        return "\n\n".join(parts)

    def active_quests(self, state: GameState, limit: int = 6) -> str:
        lines = []
        for q in self.db.quests(state.quests)[:limit]:
            obj_text = "; ".join(x.strip() for x in (q["objectives"] or "").splitlines() if x.strip())
            lines.append(f"- {q['title']}: {_clip(obj_text or q['text'] or '', 160)}")
        return "\n".join(lines)

    def nearby(self, state: GameState, place: Place) -> str:
        if state.player_x is None or place.zone_area is None or not state.quests:
            return ""
        near = self.db.quests_near(state.quests, place.zone_area, state.player_x * 100, state.player_y * 100,
                                   radius=self.radius)
        return "\n".join(f"- {label} for \"{q['title']}\" is close by" for q, label, _ in near[:4])

    def _messages(self, length: str, user: str, images: list[dict] | None = None) -> list[dict]:
        content: list[dict] | str = user
        if images:
            content = [{"type": "text", "text": user}, *images]
        return [{"role": "system", "content": SYSTEM.format(length=length)}, {"role": "user", "content": content}]

    def _bio_block(self) -> str:
        return f"\n\nThe player's character (their own notes):\n{self.bio}" if self.bio else ""

    # ---- modes ----------------------------------------------------------------------------
    def location(self, state: GameState) -> Prompt:
        place = resolve_place(self.db, state)
        sources: list[str] = []
        lore = self.place_lore(place, sources)
        quests = self.active_quests(state)
        near = self.nearby(state, place)
        where = place.label + (" (inside a dungeon)" if place.in_instance else "")
        user = (f"The player has just arrived at: {where}.\n\nLore notes:\n{lore or '(none)'}"
                + (f"\n\nTheir active quests:\n{quests}" if quests else "")
                + (f"\n\nNearby, on their path:\n{near}" if near else "")
                + self._bio_block()
                + "\n\nDescribe this place as they take it in: its look, mood and history, and if a quest "
                  "objective is close by, weave in a hint of it.")
        return Prompt(Mode.LOCATION, place.label, self._messages("two short paragraphs, under 170 words", user),
                      sources=sources)

    def npc(self, state: GameState, player_line: str = "",
            history: list[tuple[str, str]] | None = None) -> Prompt:
        if state.target_hidden or not state.npc_id:
            why = ("You cannot make out who that is right now." if state.target_hidden
                   else "Target a non-player character first, then use /lore npc.")
            return Prompt(Mode.NPC, "No one to speak with", [], note=why)
        n = self.db.npc(state.npc_id)
        if n is None:
            return Prompt(Mode.NPC, f"Unknown NPC #{state.npc_id}", [],
                          note="This character is not in the lorebook yet.")
        sources: list[str] = []
        place = resolve_place(self.db, state)
        facts = [f"Name: {n['name']}" + (f" <{n['subname']}>" if n["subname"] else "")]
        if n["faction"]:
            facts.append(f"Friendly to: {FACTION.get(n['faction'], n['faction'])}")
        if n["min_level"]:
            lvl = n["min_level"] if n["min_level"] == n["max_level"] else f"{n['min_level']}-{n['max_level']}"
            facts.append(f"Level {lvl}" + (f", {RANK[n['rank']]}" if n["rank"] in RANK else ""))
        lore = self._lore(self.db.lore_for("npc", n["npc_id"])[:1], 1400, sources)
        quotes = json.loads(n["quotes_json"] or "[]")
        quotes = [re.sub(r"<(?:class|race|name)>", "stranger", q) for q in quotes
                  if len(q) > 12 and not q.lower().startswith(("main article", "see also"))][:5]
        starts = set(json.loads(n["quest_starts_json"] or "[]"))
        ends = set(json.loads(n["quest_ends_json"] or "[]"))
        mine = [q for q in state.quests if q in starts or q in ends]
        offered = [q for q in starts if q not in state.quests][:4]
        qlines = [f"- The player is on \"{q['title']}\"" + (", which they return to this NPC"
                                                             if q["quest_id"] in ends else "")
                  for q in self.db.quests(mine)]
        qlines += [f"- This NPC can give \"{q['title']}\"" for q in self.db.quests(offered)]
        line = player_line.strip() or "(The player approaches and waits for them to speak.)"
        user = ("Play this character and answer the player in their voice, in character, in first person.\n\n"
                + "\n".join(facts) + f"\nWhere: {place.label}"
                + (f"\n\nWhat is known of them:\n{lore or n['lore_summary'] or ''}" if (lore or n["lore_summary"]) else "")
                + ("\n\nThings they have said:\n" + "\n".join(f'- "{q}"' for q in quotes) if quotes else "")
                + ("\n\nQuests between them:\n" + "\n".join(qlines) if qlines else "")
                + self._bio_block()
                + ("\n\nEarlier in this conversation:\n" + "\n".join(
                    f"Player: {a}\n{n['name']}: {b}" for a, b in (history or [])[-4:]) if history else "")
                + f"\n\nThe player says: {line}")
        system_len = "a few sentences of dialogue, under 120 words; no stage directions longer than a few words"
        msgs = self._messages(system_len, user)
        msgs[0]["content"] = msgs[0]["content"].replace("Speak in second person to the player", "Speak as the named character")
        return Prompt(Mode.NPC, n["name"], msgs, sources=sources)

    def inspect(self, state: GameState, tight: np.ndarray, wide: np.ndarray) -> Prompt:
        from .llm import image_part

        place = resolve_place(self.db, state)
        sources: list[str] = []
        lore = self.place_lore(place, sources, sub_chars=900, zone_chars=700)
        user = (f"The player is at {place.label} and points at something on their screen. The first image is a "
                "close crop centred on what they point at; the second shows the wider view.\n\n"
                f"Lore notes for this place:\n{lore or '(none)'}" + self._bio_block()
                + "\n\nSay what they are looking at and what it means here. Ignore user-interface elements "
                  "such as health bars, nameplates, chat and action bars.")
        images = [image_part(tight, 768), image_part(wide, 1024)]
        return Prompt(Mode.INSPECT, f"Looking closer: {place.label}",
                      self._messages("one paragraph, under 120 words", user, images), vision=True, sources=sources)
