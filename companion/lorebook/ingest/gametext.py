"""Tidbits quoted from Classic game text, for local builds only (see docs/tidbits.md, D-27).

The text is Blizzard's: quest description and completion text, books and letters, NPC gossip, as
shipped in the cmangos/classic-db dump (patch 1.12). This module reads that dump on the player's
own machine and picks short quotations from it; nothing it makes goes into the published database.

Every pick is deterministic: the same dump and the same lore database give the same tidbits.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import re
import sqlite3
import urllib.request
from collections import defaultdict
from pathlib import Path
from typing import Iterable

# Pinned dump: cmangos/classic-db at this commit (database GPL-3.0, game text (c) Blizzard).
DUMP_COMMIT = "9f8848e66d1abe778e21a3d2c190156613cdf63b"
DUMP_NAME = "ClassicDB_1_12_1_z2815.sql.gz"
DUMP_SHA256 = "4f92db520868ab4e566726f68b5b2e380ae781209beaf22237b4f7f04600d0c0"
DUMP_URL = f"https://raw.githubusercontent.com/cmangos/classic-db/{DUMP_COMMIT}/Full_DB/{DUMP_NAME}"
SOURCE_URL = "https://github.com/cmangos/classic-db"
LICENSE = "Blizzard game text via cmangos/classic-db (database GPL-3.0; text copyright Blizzard)"

# Tables and columns read from the dump.
TABLES: dict[str, tuple[str, ...]] = {
    "quest_template": ("entry", "Title", "Details", "OfferRewardText", "Objectives")
    + tuple(f"ObjectiveText{i}" for i in range(1, 5)) + tuple(f"ReqCreatureOrGOId{i}" for i in range(1, 5)),
    "page_text": ("entry", "text", "next_page"),
    "gameobject_template": ("entry", "type", "name", "data0"),
    "item_template": ("entry", "name", "PageText"),
    "creature_template": ("Entry", "Name", "GossipMenuId"),
    "gossip_menu": ("entry", "text_id"),
    "npc_text": tuple(f"text{i}_{g}" for i in range(8) for g in (0, 1)) + ("ID",),
    "npc_text_broadcast_text": ("Id",) + tuple(f"BroadcastTextId{i}" for i in range(8)),
    "broadcast_text": ("Id", "Text", "Text1"),
}

PER_NPC_QUEST = 3   # completion-text tidbits kept per NPC
PER_NPC_GOSSIP = 2  # gossip tidbits kept per NPC
PER_PLACE = 4       # mention tidbits kept per zone or subzone


# ---------------------------------------------------------------------------------------------
# Fetching and reading the dump
# ---------------------------------------------------------------------------------------------
def ensure_dump(dest_dir: Path, url: str = DUMP_URL, progress=print) -> Path:
    """The pinned dump in dest_dir, downloaded and checked against its SHA-256 if missing."""
    path = Path(dest_dir) / DUMP_NAME
    if path.exists() and _sha256(path) == DUMP_SHA256:
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    progress(f"downloading {url}")
    tmp = path.with_suffix(".part")
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "wow-lorebook-build"}),
                                timeout=120) as resp, open(tmp, "wb") as out:
        while chunk := resp.read(1 << 20):
            out.write(chunk)
    got = _sha256(tmp)
    if got != DUMP_SHA256:
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"{DUMP_NAME}: checksum {got} does not match the pinned {DUMP_SHA256}")
    tmp.replace(path)
    return path


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


_CREATE = re.compile(r"^CREATE TABLE `(\w+)`")
_COLUMN = re.compile(r"^\s+`(\w+)`")
_INSERT = re.compile(r"^INSERT INTO `(\w+)` VALUES ")
_TOKEN = re.compile(r"'((?:[^'\\]|\\.)*)'|(NULL)|([-+0-9.eE]+)|([(),;])", re.S)
_ESC = {"n": "\n", "r": "\r", "t": "\t", "0": "\0", "Z": "\x1a"}


def _unescape(s: str) -> str:
    return re.sub(r"\\(.)", lambda m: _ESC.get(m.group(1), m.group(1)), s, flags=re.S)


def _rows(values: str) -> Iterable[list]:
    row: list | None = None
    for m in _TOKEN.finditer(values):
        s, null, num, punct = m.groups()
        if punct == "(":
            row = []
        elif punct == ")":
            if row is not None:
                yield row
            row = None
        elif punct in (",", ";") or row is None:
            continue
        elif s is not None:
            row.append(_unescape(s))
        elif null:
            row.append(None)
        else:
            row.append(float(num) if any(c in num for c in ".eE") else int(num))


def read_dump(path: Path, tables: dict[str, tuple[str, ...]] = TABLES) -> dict[str, list[dict]]:
    """Rows of the named tables from a MySQL dump (.sql or .sql.gz), keeping only the named columns."""
    path = Path(path)
    opener = gzip.open if path.suffix == ".gz" else open
    columns: dict[str, list[str]] = {}
    out: dict[str, list[dict]] = {t: [] for t in tables}
    current = None
    with opener(path, "rt", encoding="utf-8", errors="replace") as f:
        for line in f:
            m = _CREATE.match(line)
            if m:
                current = m.group(1) if m.group(1) in tables else None
                if current:
                    columns[current] = []
                continue
            if current:
                c = _COLUMN.match(line)
                if c:
                    columns[current].append(c.group(1))
                    continue
                if line.startswith(")"):
                    current = None
                continue
            m = _INSERT.match(line)
            if not m or m.group(1) not in tables:
                continue
            name = m.group(1)
            cols = columns[name]
            want = [(cols.index(c), c) for c in tables[name] if c in cols]
            for r in _rows(line[m.end():]):
                out[name].append({c: r[i] for i, c in want if i < len(r)})
    return out


# ---------------------------------------------------------------------------------------------
# Picking sentences
# ---------------------------------------------------------------------------------------------
_SENT = re.compile(r"(?<=[.!?])[\"'”’]?\s+(?=[\"'“‘]?[A-Z])")
_PROPER = re.compile(r"(?<![.!?]\s)(?<!^)\b[A-Z][a-z'’]+(?:\s+[A-Z][a-z'’]+)*")
_IMPERATIVE = re.compile(r"^(?:bring|kill|collect|return|go|take|speak|find|slay|gather|head|travel|report|seek|"
                         r"get|deliver|destroy|recover|obtain|search|meet|hurry|come|let|please|hand|give)\b", re.I)
_NOT_NAMES = {"I", "I'm", "I've", "I'll", "I'd", "You", "Your", "We", "Our", "They", "The", "This", "That",
              "These", "Those", "It", "If", "But", "And", "So", "Now", "Yes", "No", "Oh", "Ah", "Well", "Thank",
              "Thanks", "Good", "Greetings", "Hello", "Farewell", "Perhaps", "Here", "There", "When", "What"}


def clean_text(text: str | None) -> str:
    """Game text with line-break codes turned into spaces. Sentences that keep a $ code (player
    name, class, race, gender) are dropped later by `sentences`."""
    text = re.sub(r"\$[Bb]", " ", text or "")
    return re.sub(r"\s+", " ", text).strip()


def sentences(text: str | None) -> list[str]:
    out = []
    for s in _SENT.split(clean_text(text)):
        s = s.strip().strip("\"“”")
        if "$" in s or "<" in s or re.search(r"\d", s):
            continue
        if 40 <= len(s) <= 240 and s[-1] in ".!?":
            out.append(s)
    return out


def proper_nouns(s: str) -> list[str]:
    words = []
    for m in _PROPER.finditer(s):
        w = m.group(0)
        if m.start() == 0 or w.split()[0] in _NOT_NAMES and " " not in w:
            continue
        words.append(w)
    return words


_DULL = re.compile(r"\b(?:reward|thanks?|thank you|coins?|gold|silver|payment|teach|train(?:ing|er)?|skills?|"
                   r"sell|buy|wares|profession|well done|good work|fine work|token|insignias?)\b", re.I)


def score(s: str) -> float:
    """Higher for lore-bearing sentences: proper names, a middling length, no instructions and no
    shop or reward talk."""
    if _IMPERATIVE.match(s) or _DULL.search(s):
        return 0.0
    names = proper_nouns(s)
    if not names:
        return 0.0
    return len(set(names)) + 1.0 - abs(len(s) - 130) / 260


def best(text: str | None, n: int = 1, must: re.Pattern | None = None) -> list[str]:
    """The n best sentences of a text, in text order; with `must`, only sentences it matches."""
    cand = [(score(s), i, s) for i, s in enumerate(sentences(text)) if must is None or must.search(s)]
    cand = [c for c in cand if c[0] > 0 or must is not None and not _IMPERATIVE.match(c[2])]
    top = sorted(cand, key=lambda c: (-c[0], c[1]))[:n]
    return [s for _, _, s in sorted(top, key=lambda c: c[1])]


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:40]


# ---------------------------------------------------------------------------------------------
# Tidbits
# ---------------------------------------------------------------------------------------------
def _row(entity_type: str, key, text: str, kind: str, ref: str, context: str, obscurity: int,
         quest_id: int | None = None) -> dict:
    return {"id": f"gt-{_slug(ref)}-{entity_type}-{key}-{hashlib.sha1(text.encode()).hexdigest()[:6]}",
            "entity_type": entity_type, "entity_key": str(key), "text": text, "source_kind": kind,
            "source_ref": ref, "source_url": SOURCE_URL, "license": LICENSE, "era": "classic",
            "obscurity": obscurity, "source_quest_id": quest_id, "context": context, "quote": 1}


def books(tables: dict[str, list[dict]]) -> list[tuple[str, int, str, str]]:
    """(kind, first page, title, whole text) for every book, plaque, letter or item text."""
    pages = {p["entry"]: p for p in tables["page_text"]}
    starts: dict[int, tuple[str, str]] = {}
    for g in tables["gameobject_template"]:
        if g.get("type") == 9 and g.get("data0") in pages:
            starts.setdefault(g["data0"], ("book", g["name"]))
    for it in tables["item_template"]:
        if it.get("PageText") in pages:
            starts.setdefault(it["PageText"], ("item_text", it["name"]))
    out = []
    for first, (kind, title) in sorted(starts.items()):
        texts, seen, page = [], set(), first
        while page in pages and page not in seen:
            seen.add(page)
            texts.append(pages[page]["text"] or "")
            page = pages[page]["next_page"]
        out.append((kind, first, title, " ".join(texts)))
    return out


def _gossip(tables: dict[str, list[dict]]) -> dict[int, list[tuple[int, str]]]:
    """NPC ID -> [(npc_text ID, text)] for the gossip shown when you talk to them."""
    menus = defaultdict(list)
    for g in tables["gossip_menu"]:
        menus[g["entry"]].append(g["text_id"])
    npc_text = {t["ID"]: t for t in tables["npc_text"]}
    bcast = {b["Id"]: b for b in tables["broadcast_text"]}
    via_bcast = {t["Id"]: t for t in tables["npc_text_broadcast_text"]}
    out: dict[int, list[tuple[int, str]]] = {}
    for c in tables["creature_template"]:
        texts = []
        for tid in menus.get(c.get("GossipMenuId") or 0, []):
            parts = []
            t = npc_text.get(tid)
            if t:
                parts += [t.get(f"text{i}_{g}") for i in range(8) for g in (0, 1)]
            b = via_bcast.get(tid)
            if b:
                for i in range(8):
                    row = bcast.get(b.get(f"BroadcastTextId{i}") or 0)
                    if row:
                        parts += [row.get("Text"), row.get("Text1")]
            texts += [(tid, p) for p in dict.fromkeys(p for p in parts if p)]
        if texts:
            out[c["Entry"]] = texts
    return out


def _place_names(conn: sqlite3.Connection) -> dict[str, tuple[str, int, int]]:
    """Place name -> (entity type, area ID, top-level zone ID), for names that are unambiguous and
    long enough not to be a common word."""
    rows = conn.execute("SELECT area_id, name, parent_area_id FROM zones").fetchall()
    parent = {r["area_id"]: r["parent_area_id"] for r in rows}

    def top(a: int) -> int:
        seen = set()
        while parent.get(a) is not None and parent[a] in parent and a not in seen:
            seen.add(a)
            a = parent[a]
        return a

    by_name: dict[str, list] = defaultdict(list)
    for r in rows:
        by_name[r["name"]].append(r)
    out = {}
    for name, rs in by_name.items():
        if len(name) < 6 or name.lower() in _COMMON_PLACE_WORDS:
            continue
        tops = [r for r in rs if r["parent_area_id"] is None]
        if len(rs) > 1 and len(tops) != 1:
            continue
        r = tops[0] if tops else rs[0]
        etype = "zone" if r["parent_area_id"] is None else "subzone"
        out[name] = (etype, r["area_id"], top(r["area_id"]))
    return out


_COMMON_PLACE_WORDS = {"the den", "the farm", "the mill", "the docks", "the cave", "the inn", "the bank",
                       "the tower", "the keep", "the temple", "the barracks", "the crossroads", "the mines",
                       "the ruins", "the great sea", "the dead mines", "the vault", "the stockade",
                       "the forge", "the library", "the cathedral", "the park", "the canals", "the shrine",
                       "the lake", "the river", "the road", "the bridge", "the summit", "the pools",
                       "the hall", "the throne room", "the grotto", "the hollow", "the falls", "the gates"}


def gametext_tidbits(conn: sqlite3.Connection, tables: dict[str, list[dict]]) -> list[dict]:
    """Tidbits quoted from game text, for entities in the lore database:

    - an NPC's quest completion text (seen only by players who finish that quest), obscurity 2;
    - an NPC's gossip line (seen only by players who talk to them), obscurity 1;
    - a sentence naming a zone or subzone in a book, or in a quest from another zone, obscurity 3.
    """
    out: list[dict] = []
    finisher = {r[0]: r[1] for r in conn.execute("SELECT quest_id, finisher_npc_id FROM quests")}
    quest_zone = {r[0]: r[1] for r in conn.execute("SELECT quest_id, zone_area_id FROM quests")}
    npc_names = {r[0]: r[1] for r in conn.execute("SELECT npc_id, name FROM npcs")}

    # NPC completion text
    by_npc: dict[int, list[tuple]] = defaultdict(list)
    for q in tables["quest_template"]:
        npc = finisher.get(q["entry"])
        if npc not in npc_names:
            continue
        for s in best(q.get("OfferRewardText"), 2):
            by_npc[npc].append((-score(s), q["entry"], s, q["Title"]))
    for npc, cands in sorted(by_npc.items()):
        for _, qid, s, title in sorted(cands)[:PER_NPC_QUEST]:
            out.append(_row("npc", npc, s, "quest_text", f"quest {qid} {title}, completion text",
                            f'{npc_names[npc]}, on finishing "{title}"', 2, qid))

    # NPC gossip
    for npc, texts in sorted(_gossip(tables).items()):
        if npc not in npc_names:
            continue
        cands = [(-score(s), tid, s) for tid, t in texts for s in best(t, 1)]
        for _, tid, s in sorted(cands)[:PER_NPC_GOSSIP]:
            out.append(_row("npc", npc, s, "npc_line", f"npc_text {tid}", npc_names[npc], 1))

    # Places named in books and in other zones' quests
    names = _place_names(conn)
    if names:
        pattern = re.compile(r"(?<![\w'])(" + "|".join(re.escape(n) for n in sorted(names, key=len, reverse=True))
                             + r")(?![\w'])")
        texts: list[tuple] = []  # kind, ref, context, quest, zone, text
        for kind, first, title, text in books(tables):
            texts.append((kind, f"page_text {first} ({title})", f'the {"book" if kind == "book" else "text"} "{title}"',
                          None, None, text))
        for q in tables["quest_template"]:
            text = " ".join(x for x in (q.get("Details"), q.get("OfferRewardText")) if x)
            texts.append(("quest_text", f"quest {q['entry']} {q['Title']}", f'the quest "{q["Title"]}"',
                          q["entry"], quest_zone.get(q["entry"]), text))
        by_place: dict[tuple[str, int], list[tuple]] = defaultdict(list)
        for kind, ref, context, qid, qzone, text in texts:
            for s in sentences(text):
                if _IMPERATIVE.match(s) or _DULL.search(s):
                    continue
                for name in dict.fromkeys(pattern.findall(s)):
                    etype, area, zone = names[name]
                    if qid is not None and qzone in (area, zone):
                        continue  # a quest in the same zone: players there read it anyway
                    by_place[(etype, area)].append((-score(s), ref, s, kind, context, qid))
        for (etype, area), cands in sorted(by_place.items()):
            used_refs: set[str] = set()
            kept = 0
            for _, ref, s, kind, context, qid in sorted(cands):
                if ref in used_refs:
                    continue
                used_refs.add(ref)
                out.append(_row(etype, area, s, kind, ref, context, 3, qid))
                kept += 1
                if kept >= PER_PLACE:
                    break
    return _dedupe(out)


# ---------------------------------------------------------------------------------------------
# Quest log text and NPC speech, put back into a public database (local builds, D-29)
# ---------------------------------------------------------------------------------------------
def restore_quest_text(conn: sqlite3.Connection, tables: dict[str, list[dict]]) -> int:
    """Fill in what public builds leave out of `quests`: the quest log's objective summary and its
    own objective labels (where the game has one; otherwise the label made from the name stays).
    Returns the number of quests changed."""
    by_id = {q["entry"]: q for q in tables["quest_template"]}
    changed = 0
    for row in conn.execute("SELECT quest_id, text, objectives, coords_json FROM quests").fetchall():
        q = by_id.get(row["quest_id"])
        if not q:
            continue
        text = clean_text(q.get("Objectives")) or None
        labels = {}
        for i in range(1, 5):
            target, label = q.get(f"ReqCreatureOrGOId{i}") or 0, clean_text(q.get(f"ObjectiveText{i}"))
            if target and label:
                labels[("npc", target) if target > 0 else ("object", -target)] = label
        coords = json.loads(row["coords_json"] or "{}")
        old_labels = [o.get("text") for o in coords.get("objectives", [])]
        for o in coords.get("objectives", []):
            o["text"] = labels.get((o.get("type"), o.get("id")), o.get("text"))
        relabel = dict(zip(old_labels, [o.get("text") for o in coords.get("objectives", [])]))
        lines = [relabel.get(x, x) for x in (row["objectives"] or "").splitlines()]
        new = (text or row["text"], "\n".join(lines), json.dumps(coords))
        if new != (row["text"], row["objectives"], row["coords_json"]):
            conn.execute("UPDATE quests SET text=?, objectives=?, coords_json=? WHERE quest_id=?", (*new, row["quest_id"]))
            changed += 1
    conn.commit()
    return changed


def restore_npc_quotes(conn: sqlite3.Connection, tables: dict[str, list[dict]], n: int = 3) -> int:
    """Give NPCs without quotes up to `n` lines of their own gossip, for their voice in NPC chat.
    Returns the number of NPCs given quotes."""
    known = {r[0] for r in conn.execute("SELECT npc_id FROM npcs WHERE quotes_json IS NULL OR quotes_json='[]'")}
    changed = 0
    for npc, texts in sorted(_gossip(tables).items()):
        if npc not in known:
            continue
        said = list(dict.fromkeys(s for _, t in texts for s in sentences(t) if not _DULL.search(s)))[:n]
        if said:
            conn.execute("UPDATE npcs SET quotes_json=? WHERE npc_id=?", (json.dumps(said), npc))
            changed += 1
    conn.commit()
    return changed


def _dedupe(rows: list[dict]) -> list[dict]:
    seen, out = set(), []
    for r in rows:
        k = (r["entity_type"], r["entity_key"], r["text"])
        if k not in seen and r["id"] not in seen:
            seen.add(k)
            seen.add(r["id"])
            out.append(r)
    return out


def dump_summary(tables: dict[str, list[dict]]) -> str:
    return json.dumps({t: len(rows) for t, rows in tables.items()})
