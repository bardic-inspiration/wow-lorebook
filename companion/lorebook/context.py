"""What the overlay shows for each mode, assembled from the lore library with no model call
(SPEC.md "Companion"; docs/lore-library.md).

Location: a snippet about this place (or the nearest broader one) and an aside about something
          found here, plus a line on quests close by.
NPC:      a snippet about the target, or about what it belongs to.
Inspect:  what the cursor is on: the hovered creature or named object straight from the library;
          anything else goes through the inspect query (lorebook.inspectq) first, which only names
          what it sees, and then the library.

Zones the library doesn't cover yet show their deepest tidbit and fact-card lines instead.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from . import facts as F
from . import tidbitpick as T
from .db import LoreDB
from .library import (ASIDE_FACETS, LOCAL_TIERS, LOCATION_FACETS, NPC_FACETS, Library, Pick, PlaceRef, Query,
                      default_facets)
from .protocol import GameState, Mode, hover_hash


@dataclass
class Place(PlaceRef):
    zone_name: str = ""
    subzone_name: str = ""
    in_instance: bool = False

    @property
    def label(self) -> str:
        if self.subzone_name and self.subzone_name != self.zone_name:
            return f"{self.subzone_name}, {self.zone_name}" if self.zone_name else self.subzone_name
        return self.zone_name or "somewhere in Azeroth"


@dataclass
class Narration:
    mode: Mode
    title: str
    text: str = ""
    sources: list[str] = field(default_factory=list)
    note: str = ""          # footer line, e.g. "The lorebook knows little of this place yet."
    shown: list[str] = field(default_factory=list)  # snippet and tidbit IDs, marked seen when shown
    facts: list[str] = field(default_factory=list)  # for the journal: what a derivative snippet rests on
    picks: list[Pick] = field(default_factory=list)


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


def nearby_line(db: LoreDB, state: GameState, place: Place, radius: float) -> str:
    """One line on the player's quests close by, or ''."""
    if state.player_x is None or place.zone_area is None or not state.quests:
        return ""
    near = db.quests_near(state.quests, place.zone_area, state.player_x * 100, state.player_y * 100, radius=radius)
    if not near:
        return ""
    q, label, _ = near[0]
    if label == "quest giver":
        return f"Close by: the quest giver for \u201c{q['title']}\u201d."
    if label == "turn-in":
        return f"Close by: where you hand in \u201c{q['title']}\u201d."
    return f"Close by, for \u201c{q['title']}\u201d: {label.rstrip('.')}."


def _join(picks: list[Pick]) -> tuple[str, list[str], list[str], list[str]]:
    """(text, sources, shown IDs, journal notes) for picked snippets."""
    text = "\n\n".join(p.snippet.text for p in picks)
    sources = list(dict.fromkeys(u for p in picks for u in p.snippet.sources))
    notes = [f"Our own reading, drawn from: {p.snippet.basis}" for p in picks if p.snippet.source_kind == "derivative"]
    notes += [f"Hearsay from the RPG: {p.snippet.text[:60]}\u2026" for p in picks if p.snippet.era == "rpg"]
    return text, sources, [p.snippet.id for p in picks], notes


class Narrator:
    def __init__(self, db: LoreDB, library: Library | None = None, seen: T.SeenList | None = None,
                 radius: float = 6.0):
        self.db = db
        self.lib = library if library is not None else Library.from_conn(db.conn)
        self.seen = seen
        self.radius = radius

    # ---- shared -----------------------------------------------------------------------------
    def _narration(self, mode: Mode, title: str, picks: list[Pick], extra: str = "", note: str = "") -> Narration:
        text, sources, shown, notes = _join(picks)
        if extra:
            text = f"{text}\n\n{extra}" if text else extra
        return Narration(mode, title, text, sources, note, shown, notes, picks)

    def _stopgap(self, mode: Mode, title: str, place: Place, npc_id: int | None = None, extra: str = "",
                 npc=None, quests: tuple[int, ...] = ()) -> Narration:
        """No library here yet: the deepest unseen tidbit, else a fact card's lines."""
        levels: list[tuple[str, tuple[str, ...], int | None]] = []
        if npc_id:
            levels.append(("npc", ("npc",), npc_id))
        if place.subzone_area is not None and place.subzone_area != place.zone_area:
            levels.append(("place", ("subzone",), place.subzone_area))
        if not npc_id:
            levels.append(("place", ("zone", "dungeon"), place.zone_area))
        tid = T.pick(self.db, levels, quests, self.seen)
        lines, sources, shown = [], [], []
        if tid:
            lines.append(tid.plain())
            sources.append(tid.source_url)
            shown.append(tid.id)
        if not lines:
            card = None
            if npc is not None:
                card = F.npc_card(self.db, npc)
            elif place.subzone_area is not None and place.subzone_area != place.zone_area:
                card = F.place_card(self.db, place.subzone_area, place.subzone_name, ("subzone",), place.zone_name)
            if card is None and npc is None:
                card = F.place_card(self.db, place.zone_area, place.zone_name, ("dungeon", "zone"))
            if card is not None:
                lines.append(" ".join([card.identity, *card.facts[:2]]))
                sources += card.sources[:1]
        if not lines:
            lines.append(f"The lorebook knows little of {place.label} yet." if npc is None
                         else "The lorebook knows little of them yet.")
        if extra:
            lines.append(extra)
        return Narration(mode, title, "\n\n".join(lines), [s for s in sources if s], "", shown)

    # ---- modes ------------------------------------------------------------------------------
    def location(self, state: GameState) -> Narration:
        place = resolve_place(self.db, state)
        near = nearby_line(self.db, state, place, self.radius)
        title = place.label + (" (dungeon)" if place.in_instance and place.subzone_name else "")
        pe = self.lib.place_entity(place)
        if pe is None:
            return self._stopgap(Mode.LOCATION, title, place, extra=near, quests=state.quests)
        first = self.lib.pick(Query(pe.id, facets=LOCATION_FACETS), place, self.seen)
        picks = [first] if first else []
        if first:
            aside = self.lib.pick(Query(pe.id, facets=ASIDE_FACETS), place, self.seen, exclude=[first.snippet.id],
                                  tiers=LOCAL_TIERS, repeat=False)
            if aside:
                picks.append(aside)
        return self._narration(Mode.LOCATION, title, picks, near)

    def npc(self, state: GameState) -> Narration:
        if state.target_hidden or not state.npc_id:
            why = ("You cannot make out who that is right now." if state.target_hidden
                   else "Target a non-player character first, then press the NPC button.")
            return Narration(Mode.NPC, "No one to speak of", note=why, text=why)
        n = self.db.npc(state.npc_id)
        if n is None:
            return Narration(Mode.NPC, f"Unknown NPC #{state.npc_id}", "This character is not in the lorebook yet.")
        place = resolve_place(self.db, state)
        title = n["name"]
        e = self.lib.entity_for_npc(n["npc_id"])
        if e is None:
            return self._stopgap(Mode.NPC, title, place, n["npc_id"], npc=n, quests=state.quests)
        pick = self.lib.pick(Query(e.id, facets=NPC_FACETS), place, self.seen)
        return self._narration(Mode.NPC, title, [pick] if pick else [])

    def inspect_target(self, state: GameState) -> tuple[Place, object | None, str]:
        """(place, the library entity for what the cursor is on or None, its name if known).

        A hovered creature comes with its NPC ID and a hash of its name; an object only with the
        hash. With nothing hovered the NPC ID is the target's."""
        place = resolve_place(self.db, state)
        npc = self.db.npc(state.npc_id) if state.npc_id else None
        hovered_npc = npc is not None and state.hover_hash and hover_hash(npc["name"]) == state.hover_hash
        name = ""
        if npc is not None and (hovered_npc or not state.hover_hash):
            name = npc["name"]
            e = self.lib.entity_for_npc(npc["npc_id"])
            if e is not None:
                return place, e, name
        if state.hover_hash:
            e = self.lib.entity_for_hover(state.hover_hash, place)
            if e is not None:
                return place, e, name or e.name
            name = name if hovered_npc else (self.db.hover_name(state.hover_hash) or name)
        return place, None, name

    def inspect(self, state: GameState, query: Query, name: str = "", note: str = "") -> Narration:
        """Inspect from a query: the library entity, or the kind of thing seen and the place."""
        place = resolve_place(self.db, state)
        e = self.lib.entities.get(query.entity) if query.entity else None
        if not query.facets:
            query = Query(query.entity, query.kind, default_facets(e.kind if e else query.kind), query.what)
        what = (e.name if e else "") or name or query.what
        title = f"Looking closer: {what}" if what else f"Looking closer: {place.label}"
        if not self.lib.has_zone(place.zone_area):
            out = self._stopgap(Mode.INSPECT, title, place, quests=state.quests)
            out.note = note
            return out
        pick = self.lib.pick(query, place, self.seen)
        return self._narration(Mode.INSPECT, title, [pick] if pick else [], note=note)
