"""Fact picking and prompt templates for the three modes (see SPEC.md "Narration").

Location (text): where am I? Subzone and zone fact cards, nearby quest objectives, the bio.
NPC (text):      talk to the target. Its fact card, quests between you, two quotes, the player's line.
Inspect (VLM):   what is under the cursor? Place facts plus a tight and a wide screenshot crop.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field

import numpy as np

from . import bio as biomod
from . import facts as F
from . import tidbitpick as T
from .db import LoreDB
from .protocol import GameState, Mode

SYSTEM = (
    "You are the Lorebook, a narrator for a player in World of Warcraft: Forever, a Classic-era Azeroth "
    "(the time of the original game, before later expansions). {voice} Write plain, vivid prose. "
    "Use only the facts you are given and what a traveller could see or hear; do not invent names, "
    "events or game mechanics. Never mention facts, notes, prompts or that you are an AI."
)
VOICE_NARRATOR = "Speak to the player in second person."
VOICE_CHARACTER = "Speak as the named character, in first person."
MAX_FACTS = 8
REPLY_TOKENS = 100  # 2 or 3 short sentences; a reply cut off mid-sentence is trimmed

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
    fallback: str = ""  # the picked facts as plain text, shown if the model is slow or down
    facts: list[str] = field(default_factory=list)
    max_tokens: int = REPLY_TOKENS  # the reply's budget; an endpoint's max_tokens can only lower it
    tidbit_id: str = ""  # the tidbit woven in, marked seen once the narration is shown

    @property
    def cache_key(self) -> str:
        """Same messages, same answer: text prompts are cached by their content. Vision prompts
        carry a fresh screenshot, so they never are."""
        if self.vision or self.note or not self.messages:
            return ""
        blob = json.dumps([self.mode.value, self.messages], sort_keys=True, ensure_ascii=False)
        return hashlib.sha1(blob.encode()).hexdigest()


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


def _bullets(lines: list[str]) -> str:
    return "\n".join(f"- {x}" for x in lines)


class ContextBuilder:
    """Picks facts by a fixed priority and fills a short prompt template. The model only turns
    the facts into two or three sentences of prose."""

    def __init__(self, db: LoreDB, bio_text: str = "", radius: float = 6.0, seen: T.SeenList | None = None):
        self.db = db
        self.bio = biomod.for_prompt(bio_text)
        self.radius = radius
        self.seen = seen

    # ---- pieces ----------------------------------------------------------------------------
    def place_cards(self, place: Place) -> tuple[F.Card | None, F.Card | None]:
        """(subzone card, zone or dungeon card); either can be None."""
        sub = None
        if place.subzone_area is not None and place.subzone_area != place.zone_area:
            sub = F.place_card(self.db, place.subzone_area, place.subzone_name, ("subzone",), place.zone_name)
        zone = F.place_card(self.db, place.zone_area, place.zone_name, ("dungeon", "zone"))
        return sub, zone

    def nearby(self, state: GameState, place: Place) -> list[str]:
        if state.player_x is None or place.zone_area is None or not state.quests:
            return []
        near = self.db.quests_near(state.quests, place.zone_area, state.player_x * 100, state.player_y * 100,
                                   radius=self.radius)
        by_label: dict[str, list[str]] = {}
        for q, label, _ in near:
            by_label.setdefault(label, []).append(f"\"{q['title']}\"")
        out = []
        for label, titles in list(by_label.items())[:2]:
            quests = " and ".join(titles[:2])
            if label in ("quest giver", "turn-in"):
                what = "the quest giver" if label == "quest giver" else "where you hand in"
                out.append(f"Close by: {what} for {quests}.")
            else:
                out.append(f"Close by, for {quests}: {label.rstrip('.')}.")
        return out

    def place_facts(self, place: Place, nearby: list[str], limit: int = MAX_FACTS) -> tuple[list[str], list[str], list[str]]:
        """Fixed priority: subzone identity and facts, nearby quest objectives, zone identity and
        facts, then a hook. Returns (facts, mood words, sources)."""
        sub, zone = self.place_cards(place)
        facts: list[str] = [sub.identity, *sub.facts[:3]] if sub else []
        facts += nearby[:2]
        if zone:
            facts.append(zone.identity)
        hook = (sub.hook if sub else "") or (zone.hook if zone else "")
        if zone:
            room = limit - len(facts) - (1 if hook else 0)
            facts += zone.facts[:max(0, min(room, 2 if sub else 4))]
        if hook:
            facts.append(hook)
        mood = (sub.mood if sub and sub.mood else zone.mood if zone else [])[:3]
        sources = [u for c in (sub, zone) if c for u in c.sources[:1]]
        return list(dict.fromkeys(facts))[:limit], mood, sources

    def _messages(self, voice: str, user: str, images: list[dict] | None = None) -> list[dict]:
        content: list[dict] | str = user
        if images:
            content = [{"type": "text", "text": user}, *images]
        return [{"role": "system", "content": SYSTEM.format(voice=voice)}, {"role": "user", "content": content}]

    def _bio_line(self) -> str:
        if not self.bio:
            return ""
        one = " ".join(self.bio.split())
        return "\nThe player's character: " + (one if len(one) <= 200 else one[:200].rsplit(" ", 1)[0] + "…")

    @staticmethod
    def _fallback(facts: list[str], tidbit: T.Tidbit | None = None) -> str:
        lines = facts[:4] + [tidbit.plain()] if tidbit else facts[:5]
        return "\n".join(f"• {x}" for x in lines)

    def tidbit(self, state: GameState, place: Place, npc_id: int | None = None) -> T.Tidbit | None:
        """At most one tidbit: the NPC's (NPC chat), then the subzone's, then the zone's (Location)."""
        levels: list[tuple[str, tuple[str, ...], int | None]] = []
        if npc_id:
            levels.append(("npc", ("npc",), npc_id))
        if place.subzone_area is not None and place.subzone_area != place.zone_area:
            levels.append(("place", ("subzone",), place.subzone_area))
        if not npc_id:
            levels.append(("place", ("zone", "dungeon"), place.zone_area))
        return T.pick(self.db, levels, state.quests, self.seen)

    @staticmethod
    def _sources(sources: list[str], tidbit: T.Tidbit | None) -> list[str]:
        return list(dict.fromkeys(sources + ([tidbit.source_url] if tidbit and tidbit.source_url else [])))

    # ---- modes ----------------------------------------------------------------------------
    def location(self, state: GameState) -> Prompt:
        place = resolve_place(self.db, state)
        tid = self.tidbit(state, place)
        facts, mood, sources = self.place_facts(place, self.nearby(state, place), MAX_FACTS - (1 if tid else 0))
        if not facts:
            facts = [f"{place.label}, a place the lorebook knows little about."]
        where = place.label + (" (inside a dungeon)" if place.in_instance else "")
        user = (f"Place: {where}"
                + (f"\nMood: {', '.join(mood)}" if mood else "")
                + f"\nFacts:\n{_bullets(facts)}"
                + (f"\n{tid.line('narrator')}" if tid else "")
                + self._bio_line()
                + "\n\nThe player has just arrived. In 2 or 3 short sentences (under 60 words), tell them what they see and "
                  "what this place is, using a few of the facts. If a quest is close by, end with a hint of it.")
        return Prompt(Mode.LOCATION, place.label, self._messages(VOICE_NARRATOR, user),
                      sources=self._sources(sources, tid), fallback=self._fallback(facts, tid), facts=facts,
                      tidbit_id=tid.id if tid else "")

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
        place = resolve_place(self.db, state)
        card = F.npc_card(self.db, n)
        starts = set(json.loads(n["quest_starts_json"] or "[]"))
        ends = set(json.loads(n["quest_ends_json"] or "[]"))
        mine = [q for q in state.quests if q in starts or q in ends]
        offered = sorted(q for q in starts if q not in state.quests)[:2]
        qlines = [f"The player is on {F.quest_line(q)}" + (" (they hand it in to you)" if q["quest_id"] in ends else "")
                  for q in self.db.quests(mine)[:2]]
        qlines += [f"You can give the quest {F.quest_line(q)}" for q in self.db.quests(offered)][:max(0, 2 - len(qlines))]
        facts = list(dict.fromkeys([*card.facts[:4], *qlines, *([card.hook] if card.hook else [])]))[:6]
        said = F.quotes(n)
        tid = self.tidbit(state, place, n["npc_id"])
        line = player_line.strip() or "(The player approaches and waits for you to speak.)"
        user = (f"You are {card.name}" + (f" <{n['subname']}>" if n["subname"] and card.origin == "authored" else "")
                + f". {card.identity}\nWhere: {place.label}"
                + (f"\nFacts:\n{_bullets(facts)}" if facts else "")
                + ("\nThings you have said (your voice):\n" + _bullets([f'"{q}"' for q in said]) if said else "")
                + (f"\n{tid.line('character')}" if tid else "")
                + self._bio_line()
                + ("\n\nEarlier in this conversation:\n" + "\n".join(
                    f"Player: {a}\nYou: {b}" for a, b in (history or [])[-2:]) if history else "")
                + f"\n\nThe player says: {line}\nAnswer in character in 2 or 3 short sentences (under 60 words).")
        return Prompt(Mode.NPC, n["name"], self._messages(VOICE_CHARACTER, user),
                      sources=self._sources(card.sources[:1], tid),
                      fallback=self._fallback([card.identity, *card.facts], tid), facts=[card.identity, *facts],
                      tidbit_id=tid.id if tid else "")

    def inspect(self, state: GameState, tight: np.ndarray, wide: np.ndarray) -> Prompt:
        from .llm import image_part

        place = resolve_place(self.db, state)
        facts, _, sources = self.place_facts(place, [], limit=5)
        user = (f"Place: {place.label}\nFacts:\n{_bullets(facts) if facts else '- (none)'}" + self._bio_line()
                + "\n\nThe player points at something on their screen. The first image is a close crop centred "
                  "on it; the second shows the wider view. In 2 short sentences (under 45 words), say what they are looking at and "
                  "what it means here. Ignore health bars, nameplates, chat and action bars.")
        images = [image_part(tight, 768), image_part(wide, 1024)]
        return Prompt(Mode.INSPECT, f"Looking closer: {place.label}",
                      self._messages(VOICE_NARRATOR, user, images), vision=True, sources=sources,
                      fallback=self._fallback(facts), facts=facts)
