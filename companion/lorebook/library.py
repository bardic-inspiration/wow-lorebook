"""The lore library: entities and the snippets written about them, and the resolver that picks one
snippet for a query (docs/lore-library.md).

An entity is one thing a player can meet or ask about: a place, a kind of creature, a plant, an
object, a person, a group, a topic. Entities form a tree (`parent`, most specific at the leaves) and
a web (`related`). A snippet is two or three sentences of lore, written ahead of time, about one
entity (`about`), naming others it touches (`also`), tagged with facets (what angle it takes).

A query names an entity, or only a kind of thing, plus the facets wanted. The resolver walks a
ladder from the most specific snippets to the most general and takes the first rung that has one
not shown lately; inside a rung it prefers the wanted facets, then the deeper cut, then the one
shown least recently. The same query and seen list always give the same pick.
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from typing import Iterable

KINDS = ("place", "structure", "creature", "plant", "mineral", "object", "person", "group", "topic")
FACETS = ("biology", "ecology", "history", "legend", "belief", "faction", "trade", "geography", "naming",
          "hazard", "rumor", "craft")
# What the inspect query may say it sees, and the entity kinds each can mean.
SUBJECT_KINDS = {
    "creature": ("creature",),
    "plant": ("plant",),
    "person": ("person", "group"),
    "structure": ("structure", "place"),
    "object": ("object", "structure"),
    "mineral": ("mineral",),
    "terrain": ("place", "topic"),
    "water": ("place", "topic"),
    "unknown": (),
}
SOURCE_KINDS = ("wiki", "derivative")
ERAS = ("classic", "rpg")

LOCATION_FACETS = ("history", "legend", "geography", "faction", "belief", "rumor")
ASIDE_FACETS = ("ecology", "biology", "rumor", "belief", "trade", "naming", "craft", "hazard")
NPC_FACETS = ("faction", "history", "rumor", "belief", "legend")
KIND_FACETS = {
    "creature": ("biology", "ecology", "hazard", "legend"),
    "plant": ("biology", "craft", "ecology", "legend"),
    "person": ("faction", "history", "rumor"),
    "structure": ("history", "legend", "belief"),
    "object": ("history", "legend", "trade"),
    "mineral": ("biology", "trade", "hazard"),
    "terrain": ("geography", "legend", "history"),
    "water": ("geography", "ecology", "legend"),
}
LOCAL_TIERS = ("entity", "mentions", "related")


@dataclass(frozen=True)
class Entity:
    id: str
    kind: str
    name: str
    zone_area: int | None = None
    parent: str | None = None
    summary: str = ""
    areas: tuple[int, ...] = ()   # place entities: the area IDs they stand for
    where: tuple[int, ...] = ()   # where it is found (subzone area IDs); () = anywhere in its zone
    related: tuple[tuple[str, str], ...] = ()  # (entity id, relation)


@dataclass(frozen=True)
class Snippet:
    id: str
    about: str
    text: str
    facets: tuple[str, ...] = ()
    also: tuple[str, ...] = ()
    obscurity: int = 2
    sources: tuple[str, ...] = ()
    source_kind: str = "wiki"
    basis: str = ""
    era: str = "classic"
    where: tuple[int, ...] = ()


@dataclass(frozen=True)
class Query:
    entity: str | None = None
    kind: str | None = None          # a key of SUBJECT_KINDS, when no entity is known
    facets: tuple[str, ...] = ()
    what: str = ""                   # a few words on what was seen, from the inspect query


@dataclass(frozen=True)
class Pick:
    snippet: Snippet
    tier: str
    entity: Entity | None


@dataclass
class PlaceRef:
    """The parts of a resolved place the library needs (context.Place has them)."""
    zone_area: int | None = None
    subzone_area: int | None = None


class Library:
    def __init__(self, entities: Iterable[Entity] = (), snippets: Iterable[Snippet] = (),
                 npcs: dict[int, str] | None = None, names: dict[int, list[str]] | None = None):
        self.entities = {e.id: e for e in entities}
        self.snippets = {s.id: s for s in snippets}
        self.npcs = dict(npcs or {})
        self.names = {k: list(v) for k, v in (names or {}).items()}
        self.children: dict[str, list[str]] = {}
        self.links: dict[str, list[str]] = {}
        self.by_area: dict[int, str] = {}
        self.zones: set[int] = set()
        for e in self.entities.values():
            if e.parent:
                self.children.setdefault(e.parent, []).append(e.id)
            for to, _ in e.related:
                self.links.setdefault(e.id, []).append(to)
                self.links.setdefault(to, []).append(e.id)
            for a in e.areas:
                self.by_area.setdefault(a, e.id)
            if e.zone_area is not None:
                self.zones.add(e.zone_area)
        self.about: dict[str, list[Snippet]] = {}
        self.mentions: dict[str, list[Snippet]] = {}
        for s in sorted(self.snippets.values(), key=lambda s: s.id):
            self.about.setdefault(s.about, []).append(s)
            for o in s.also:
                self.mentions.setdefault(o, []).append(s)

    # ---- loading ----------------------------------------------------------------------------
    @classmethod
    def from_conn(cls, conn: sqlite3.Connection) -> "Library":
        """The library in a built database; empty for databases built before it."""
        try:
            erows = conn.execute("SELECT * FROM lib_entities").fetchall()
            srows = conn.execute("SELECT * FROM lib_snippets").fetchall()
            nrows = conn.execute("SELECT npc_id, entity_id FROM lib_npcs").fetchall()
            hrows = conn.execute("SELECT crc24, entity_id FROM lib_names").fetchall()
        except sqlite3.OperationalError:
            return cls()
        ents = [Entity(r["id"], r["kind"], r["name"], r["zone_area"], r["parent"], r["summary"] or "",
                       tuple(json.loads(r["areas_json"] or "[]")), tuple(json.loads(r["where_json"] or "[]")),
                       tuple((x["to"], x.get("rel", "")) for x in json.loads(r["related_json"] or "[]")))
                for r in erows]
        snips = [Snippet(r["id"], r["about"], r["text"], tuple(json.loads(r["facets_json"] or "[]")),
                         tuple(json.loads(r["also_json"] or "[]")), r["obscurity"],
                         tuple(json.loads(r["sources_json"] or "[]")), r["source_kind"], r["basis"] or "",
                         r["era"] or "classic", tuple(json.loads(r["where_json"] or "[]")))
                 for r in srows]
        names: dict[int, list[str]] = {}
        for crc, eid in hrows:
            names.setdefault(crc, []).append(eid)
        return cls(ents, snips, {n: e for n, e in nrows}, names)

    # ---- lookups ----------------------------------------------------------------------------
    def has_zone(self, zone_area: int | None) -> bool:
        return zone_area in self.zones

    def place_entity(self, place: PlaceRef) -> Entity | None:
        for area in (place.subzone_area, place.zone_area):
            if area is not None and area in self.by_area:
                return self.entities[self.by_area[area]]
        return None

    def entity_for_npc(self, npc_id: int) -> Entity | None:
        eid = self.npcs.get(npc_id)
        return self.entities.get(eid) if eid else None

    def entity_for_hover(self, crc24: int, place: PlaceRef) -> Entity | None:
        """The entity whose name or alias is what the cursor was on. Several entities can share a name
        (the same herb in two zones): prefer one found in this subzone, then this zone."""
        if not crc24:
            return None
        ids = [i for i in self.names.get(crc24, []) if i in self.entities]
        if not ids:
            return None

        def rank(eid: str) -> tuple:
            e = self.entities[eid]
            here = place.subzone_area is not None and place.subzone_area in e.where
            return (not here, e.zone_area != place.zone_area, bool(e.where) and not here, eid)
        return self.entities[min(ids, key=rank)]

    def ancestors(self, eid: str) -> list[Entity]:
        out, seen = [], {eid}
        e = self.entities.get(eid)
        while e is not None and e.parent and e.parent not in seen:
            seen.add(e.parent)
            e = self.entities.get(e.parent)
            if e is not None:
                out.append(e)
        return out

    def found_here(self, e: Entity, place: PlaceRef) -> bool:
        if e.zone_area is not None and place.zone_area is not None and e.zone_area != place.zone_area:
            return False
        return not e.where or place.subzone_area in e.where

    def candidates(self, place: PlaceRef, limit: int = 40) -> list[Entity]:
        """Things a player could be pointing at here, for the inspect query: entities of this zone
        that are not places or topics, found in this subzone (first) or anywhere in the zone."""
        if place.zone_area is None:
            return []
        out = [e for e in self.entities.values()
               if e.zone_area == place.zone_area and e.kind not in ("place", "topic") and self.found_here(e, place)
               and (e.id in self.about or e.id in self.mentions)]
        out.sort(key=lambda e: (not (place.subzone_area in e.where), e.kind, e.id))
        return out[:limit]

    # ---- resolving --------------------------------------------------------------------------
    def ladder(self, query: Query, place: PlaceRef) -> list[tuple[str, list[Snippet]]]:
        """Rungs from the most specific snippets to the most general (see the module docstring)."""
        tiers: list[tuple[str, list[Snippet]]] = []
        e = self.entities.get(query.entity) if query.entity else None
        if e is not None:
            tiers.append(("entity", self.about.get(e.id, [])))
            tiers.append(("mentions", self.mentions.get(e.id, [])))
            near = list(dict.fromkeys(self.links.get(e.id, []) + self.children.get(e.id, [])))
            tiers.append(("related", [s for r in near for s in self.about.get(r, [])]))
            for a in self.ancestors(e.id):
                tiers.append(("broader", self.about.get(a.id, [])))
        if query.kind in SUBJECT_KINDS and SUBJECT_KINDS[query.kind]:
            kinds = SUBJECT_KINDS[query.kind]
            ents = sorted((x for x in self.entities.values() if x.kind in kinds and x.kind != "place"
                           and x.zone_area == place.zone_area and self.found_here(x, place)),
                          key=lambda x: (not x.where, x.id))
            tiers.append(("kind", [s for x in ents for s in self.about.get(x.id, [])]))
        pe = self.place_entity(place)
        if pe is not None:
            for p in [pe, *self.ancestors(pe.id)]:
                tiers.append(("place", self.about.get(p.id, [])))
        out, used = [], set()
        for name, snips in tiers:
            keep = []
            for s in snips:
                if s.id in used or (s.where and place.subzone_area not in s.where):
                    continue
                used.add(s.id)
                keep.append(s)
            out.append((name, keep))
        return out

    def pick(self, query: Query, place: PlaceRef, seen=None, exclude: Iterable[str] = (),
             exclude_about: Iterable[str] = (), tiers: Iterable[str] | None = None,
             repeat: bool = True) -> Pick | None:
        """One snippet for the query. `seen` is a tidbitpick.SeenList (or None); `tiers` limits the
        rungs (e.g. LOCAL_TIERS for an aside); with `repeat` False, nothing shown lately is picked."""
        allowed = set(tiers) if tiers is not None else None
        skip, skip_about = set(exclude), set(exclude_about)
        recent = seen.recent() if seen else set()
        facets = tuple(query.facets)

        def age(s: Snippet) -> int:
            return seen.age(s.id) if seen else 1_000_000

        def score(s: Snippet) -> tuple:
            ranks = [facets.index(f) for f in s.facets if f in facets]
            return (min(ranks) if ranks else len(facets), -s.obscurity, -age(s), s.id)

        rungs = [(i, name, [s for s in snips if s.id not in skip and s.about not in skip_about])
                 for i, (name, snips) in enumerate(self.ladder(query, place))
                 if allowed is None or name in allowed]
        for _, name, snips in rungs:
            fresh = [s for s in snips if s.id not in recent]
            if fresh:
                s = min(fresh, key=score)
                return Pick(s, name, self.entities.get(s.about))
        # Everything here was shown lately: the one shown longest ago, the more specific rung first.
        if not repeat:
            return None
        pool = [(-age(s), i, s.id, name, s) for i, name, snips in rungs for s in snips]
        if not pool:
            return None
        *_, name, s = min(pool)
        return Pick(s, name, self.entities.get(s.about))


def default_facets(kind: str | None) -> tuple[str, ...]:
    return KIND_FACETS.get(kind or "", ("history", "legend", "biology"))


@dataclass
class Stats:
    entities: int = 0
    snippets: int = 0
    npcs: int = 0
    names: int = 0
    zones: list[str] = field(default_factory=list)
