"""Polite MediaWiki scraper for lore pages (default: warcraft.wiki.gg, CC BY-SA 3.0).

- Checks robots.txt (all groups for our agent and `*`, longest match wins, `*`/`$` wildcards) before
  every request and stops if the URL is disallowed.
- Two modes. "html" (default) reads ordinary article pages at /wiki/<Title>, one at a time; this is what
  warcraft.wiki.gg allows, since its robots.txt disallows /api.php for every crawler. "api" uses the
  MediaWiki API (raw wikitext, 20 titles per request) for wikis whose robots.txt allows it.
- One request at a time with a fixed delay (default 1.5 s), and Retry-After handling.
- Caches raw responses on disk so rebuilding the database does not refetch.
- Every entry records its page URL, licence and retrieval time.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import time
import urllib.parse
import urllib.error
import urllib.request
from html.parser import HTMLParser
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable

USER_AGENT = "WoWLorebookBuilder/0.1 (personal offline lore index; low volume)"
LICENSE = "CC BY-SA 3.0"


@dataclass
class Page:
    title: str
    url: str
    wikitext: str = ""
    clean: str | None = None  # already-cleaned text (html mode)


@dataclass
class Target:
    entity_type: str
    entity_key: str
    page_title: str


# ---------------------------------------------------------------------------------------------
# Wikitext -> plain text
# ---------------------------------------------------------------------------------------------
def _strip_nested(text: str, open_: str, close: str) -> str:
    out, depth, i = [], 0, 0
    while i < len(text):
        if text.startswith(open_, i):
            depth += 1
            i += len(open_)
        elif depth and text.startswith(close, i):
            depth -= 1
            i += len(close)
        else:
            if depth == 0:
                out.append(text[i])
            i += 1
    return "".join(out)


def clean_wikitext(text: str) -> str:
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    text = re.sub(r"<ref[^>/]*/>", "", text)
    text = re.sub(r"<ref[^>]*>.*?</ref>", "", text, flags=re.S)
    text = re.sub(r"<gallery.*?</gallery>", "", text, flags=re.S | re.I)
    text = _strip_nested(text, "{{", "}}")
    text = _strip_nested(text, "{|", "|}")
    text = re.sub(r"\[\[(?:File|Image|Category|Media):[^\[\]]*(?:\[\[[^\]]*\]\][^\[\]]*)*\]\]", "", text, flags=re.I)
    text = re.sub(r"\[\[[a-z]{2}(?:-[a-z]+)?:[^\]]*\]\]", "", text)  # interwiki
    text = re.sub(r"\[\[([^|\]]*)\|([^\]]*)\]\]", r"\2", text)
    text = re.sub(r"\[\[([^\]]*)\]\]", r"\1", text)
    text = re.sub(r"\[https?://\S+ ([^\]]+)\]", r"\1", text)
    text = re.sub(r"\[https?://\S+\]", "", text)
    text = re.sub(r"'{2,}", "", text)
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.I)
    text = re.sub(r"</?[a-zA-Z][^>]*>", "", text)
    text = re.sub(r"^[*#:;]+\s*", "- ", text, flags=re.M)
    text = re.sub(r"^=+\s*(.*?)\s*=+\s*$", r"\n## \1\n", text, flags=re.M)
    text = re.sub(r"__[A-Z]+__", "", text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


SKIP_SECTIONS = {"gallery", "references", "external links", "see also", "notes", "patch changes",
                 "videos", "media", "images", "navigation", "fan art", "trivia", "achievements",
                 "dungeon loot", "loot", "abilities", "strategy", "maps and subregions", "travel hubs",
                 # Forever is a Classic+ client: later-expansion events have not happened in its world.
                 "the burning crusade", "wrath of the lich king", "cataclysm", "mists of pandaria",
                 "warlords of draenor", "legion", "battle for azeroth", "shadowlands", "dragonflight",
                 "the war within", "midnight", "in the rpg", "in the tcg", "film universe", "speculation",
                 "phasing", "travel connections", "flight", "npcs", "vendors", "trainers", "military",
                 "quests", "notable npcs", "in hearthstone", "hearthstone", "warcraft rumble", "objectives",
                 # The game's own words, copied by the wiki: never stored as lore (D-29).
                 "gossip", "on-click", "adventure guide", "quote", "quotes", "speech", "dialogue"}


def split_sections(clean: str) -> list[tuple[str, str]]:
    parts = re.split(r"\n## (.+)\n", "\n" + clean + "\n")
    sections = [("", parts[0].strip())]
    for i in range(1, len(parts) - 1, 2):
        sections.append((parts[i].strip(), parts[i + 1].strip()))
    return sections


def lore_text(clean: str, max_chars: int = 12000) -> tuple[str, str, list[str]]:
    """Return (summary, full_text, quotes) from cleaned page text."""
    sections = split_sections(clean)
    lead = sections[0][1]
    paras = [p.strip() for p in lead.split("\n\n") if p.strip() and not p.strip().startswith("-")]
    summary = " ".join(paras[:2])[:800]
    body, quotes = [], []
    for title, content in sections:
        key = title.lower()
        if key in ("quotes", "speech", "dialogue"):
            quotes += [q.lstrip("- ").strip().strip('"') for q in content.split("\n")
                       if q.strip() and not q.strip().lstrip("- ").lower().startswith(("main article", "see also"))]
            continue
        if key in SKIP_SECTIONS:
            continue
        body.append(f"{title}\n{content}" if title else content)
    full = "\n\n".join(b for b in body if b.strip())[:max_chars]
    return summary, full, quotes[:12]


# ---------------------------------------------------------------------------------------------
# Fetching
# ---------------------------------------------------------------------------------------------
class RobotsDisallowed(RuntimeError):
    pass


class Robots:
    """robots.txt rules that apply to one user agent.

    Unlike urllib.robotparser, this merges every group that names the agent (or `*` when none does),
    supports `*` and `$` in paths, and picks the longest matching rule (Allow wins a tie)."""

    def __init__(self, text: str, agent: str):
        groups: list[tuple[list[str], list[tuple[bool, str]]]] = []
        agents: list[str] = []
        rules: list[tuple[bool, str]] = []
        for raw in text.splitlines():
            line = raw.split("#", 1)[0].strip()
            if ":" not in line:
                continue
            key, val = (x.strip() for x in line.split(":", 1))
            key = key.lower()
            if key == "user-agent":
                if rules:
                    groups.append((agents, rules))
                    agents, rules = [], []
                agents.append(val.lower())
            elif key in ("allow", "disallow") and agents:
                if val:
                    rules.append((key == "allow", val))
        if agents:
            groups.append((agents, rules))
        token = agent.split("/")[0].lower()
        mine = [r for a, rs in groups if any(x != "*" and x in token for x in a) for r in rs]
        self.rules = mine or [r for a, rs in groups if "*" in a for r in rs]

    @staticmethod
    def _regex(pattern: str) -> re.Pattern:
        end = pattern.endswith("$")
        body = re.escape(pattern.rstrip("$")).replace(r"\*", ".*")
        return re.compile(body + ("$" if end else ""))

    def allowed(self, url: str) -> bool:
        parts = urllib.parse.urlsplit(url)
        path = (parts.path or "/") + (("?" + parts.query) if parts.query else "")
        best: tuple[int, bool] | None = None
        for allow, pattern in self.rules:
            if self._regex(pattern).match(path):
                key = (len(pattern), allow)
                if best is None or key > best:
                    best = key
        return True if best is None else best[1]


# ---------------------------------------------------------------------------------------------
# Article HTML -> cleaned text (same shape as clean_wikitext output)
# ---------------------------------------------------------------------------------------------
_VOID = {"br", "img", "hr", "meta", "link", "input", "wbr", "source", "col", "area", "base", "embed", "track"}
_SKIP_TAGS = {"table", "style", "script", "figure", "sup", "noscript", "audio", "video", "math", "gallery"}
_SKIP_CLASSES = {"navbox", "toc", "thumb", "reference", "references", "mw-references-wrap", "mw-editsection",
                 "gallery", "infobox", "noprint", "metadata", "ambox", "mw-empty-elt", "printfooter",
                 "catlinks", "mw-jump-link", "portable-infobox", "tooltip", "dablink", "hatnote",
                 "mw-headline-number", "toclimit-2", "toclimit-3", "notice", "sidebar", "greybar"}


_BLOCK_TAGS = {"table", "figure", "div", "ul", "ol", "dl", "style", "script", "noscript", "audio", "video",
               "gallery", "p", "blockquote", "h2", "h3", "h4", "center", "section", "aside", "nav"}


class _ArticleParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title = ""
        self.canonical = ""
        self._in_title = False
        self._content_depth = 0  # depth inside .mw-parser-output (0 = outside)
        self._skip_depth = 0
        self._stack: list[str] = []
        self._block: list[str] | None = None
        self._kind = ""
        self.blocks: list[tuple[str, str]] = []

    def _flush(self) -> None:
        if self._block is not None:
            text = re.sub(r"\s+", " ", "".join(self._block)).strip()
            if text:
                self.blocks.append((self._kind, text))
        self._block = None

    def handle_starttag(self, tag: str, attrs) -> None:
        a = dict(attrs)
        if tag == "link" and a.get("rel") == "canonical":
            self.canonical = a.get("href", "")
        if tag == "h1" and a.get("id") == "firstHeading":
            self._in_title = True
        if tag in _VOID:
            if tag == "br" and self._block is not None and not self._skip_depth:
                self._block.append(" ")
            return
        classes = set((a.get("class") or "").split())
        if not self._content_depth:
            if tag == "div" and "mw-parser-output" in classes:
                self._content_depth = 1
                self._stack = ["div"]
            return
        self._stack.append(tag)
        if self._skip_depth:
            self._skip_depth += 1
            return
        if tag in _SKIP_TAGS or classes & _SKIP_CLASSES or a.get("role") == "navigation" \
                or "display:none" in (a.get("style") or "").replace(" ", ""):
            if tag in _BLOCK_TAGS:
                self._flush()
            self._skip_depth = 1
            return
        if tag in ("p", "li", "dd", "dt", "blockquote", "h2", "h3", "h4"):
            self._flush()
            self._block, self._kind = [], tag

    def handle_endtag(self, tag: str) -> None:
        if self._in_title and tag == "h1":
            self._in_title = False
        if not self._content_depth or tag in _VOID:
            return
        # pop to the matching tag (tolerates unclosed <p>/<li>)
        if tag not in self._stack:
            return
        while self._stack:
            top = self._stack.pop()
            if self._skip_depth:
                self._skip_depth -= 1
            elif top in ("p", "li", "dd", "dt", "blockquote", "h2", "h3", "h4"):
                self._flush()
            if top == tag:
                break
        if not self._stack:
            self._flush()
            self._content_depth = 0

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data
        if self._content_depth and not self._skip_depth and self._block is not None:
            self._block.append(data)


def html_to_clean(html: str) -> tuple[str, str, str]:
    """Return (page title, canonical URL, cleaned text) for a MediaWiki article page."""
    p = _ArticleParser()
    p.feed(html)
    p.close()
    out: list[str] = []
    for kind, text in p.blocks:
        if kind in ("h2", "h3", "h4"):
            heading = re.sub(r"\[edit\]$", "", text).strip()
            out.append(f"\n## {heading}\n")
        elif kind in ("li", "dd", "dt"):
            out.append(f"- {text}")
        else:
            out.append(f"\n{text}\n")
    clean = re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()
    return p.title.strip(), p.canonical, clean


class WikiClient:
    def __init__(self, base: str = "https://warcraft.wiki.gg", api_path: str = "/api.php",
                 delay: float = 1.5, cache_dir: Path | None = None,
                 opener: Callable[[urllib.request.Request], bytes] | None = None, mode: str = "html"):
        if mode not in ("html", "api"):
            raise ValueError("mode must be 'html' or 'api'")
        self.mode = mode
        self.base = base.rstrip("/")
        self.api = self.base + api_path
        self.delay = delay
        self.cache_dir = Path(cache_dir) if cache_dir else None
        self._open = opener or self._default_open
        self._last = 0.0
        self._robots: Robots | None = None

    @staticmethod
    def _default_open(req: urllib.request.Request) -> bytes:
        for attempt in range(4):
            try:
                with urllib.request.urlopen(req, timeout=30) as resp:
                    return resp.read()
            except urllib.error.HTTPError as exc:
                if exc.code in (429, 503) and attempt < 3:
                    time.sleep(float(exc.headers.get("Retry-After") or 10 * (attempt + 1)))
                    continue
                raise
        raise RuntimeError("unreachable")

    def _get(self, url: str) -> bytes:
        wait = self.delay - (time.monotonic() - self._last)
        if wait > 0:
            time.sleep(wait)
        self._last = time.monotonic()
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept-Encoding": "identity"})
        return self._open(req)

    def check_robots(self, url: str) -> None:
        if self._robots is None:
            try:
                text = self._get(self.base + "/robots.txt").decode("utf-8", "replace")
            except urllib.error.HTTPError as exc:
                # A missing robots.txt (404) means no restrictions; other errors stop the run.
                if exc.code != 404:
                    raise
                text = ""
            self._robots = Robots(text, USER_AGENT)
        if not self._robots.allowed(url):
            path = urllib.parse.urlsplit(url).path
            raise RobotsDisallowed(f"robots.txt disallows {path} for this user agent")

    def page_url(self, title: str) -> str:
        path = urllib.parse.quote(title.replace(" ", "_"), safe=":_()',-")
        return f"{self.base}/wiki/{path}"

    def fetch(self, titles: Iterable[str], progress: Callable[[str], None] | None = None) -> dict[str, Page]:
        """Fetch pages for titles (following redirects). Missing pages are omitted.

        Keys are the requested titles. `progress` gets a line every 50 pages in html mode."""
        titles = list(dict.fromkeys(t for t in titles if t))
        if self.mode == "html":
            return self._fetch_html(titles, progress)
        result: dict[str, Page] = {}
        for i in range(0, len(titles), 20):
            batch = titles[i:i + 20]
            params = {"action": "query", "prop": "revisions", "rvprop": "content", "rvslots": "main",
                      "redirects": "1", "format": "json", "formatversion": "2", "maxlag": "5",
                      "titles": "|".join(batch)}
            url = self.api + "?" + urllib.parse.urlencode(params)
            data = self._cached(url)
            q = data.get("query", {})
            alias = {t: t for t in batch}
            for n in q.get("normalized", []):
                for k, v in list(alias.items()):
                    if v == n["from"]:
                        alias[k] = n["to"]
            for r in q.get("redirects", []):
                for k, v in list(alias.items()):
                    if v == r["from"]:
                        alias[k] = r["to"]
            pages = {p["title"]: p for p in q.get("pages", []) if not p.get("missing")}
            for req_title, final in alias.items():
                p = pages.get(final)
                if p and p.get("revisions"):
                    text = p["revisions"][0]["slots"]["main"]["content"]
                    result[req_title] = Page(final, self.page_url(final), text)
        return result

    def _fetch_html(self, titles: list[str], progress: Callable[[str], None] | None = None) -> dict[str, Page]:
        result: dict[str, Page] = {}
        for i, title in enumerate(titles, 1):
            if progress and i % 50 == 0:
                progress(f"wiki: {i}/{len(titles)} pages, {len(result)} found")
            url = self.page_url(title)
            html = self._cached_html(url)
            if html is None:
                continue
            final_title, canonical, clean = html_to_clean(html)
            final_title = final_title or title
            canonical = canonical if canonical.startswith(self.base + "/wiki/") else self.page_url(final_title)
            if clean:
                result[title] = Page(final_title, canonical, clean=clean)
        return result

    def _cached_html(self, url: str) -> str | None:
        path = None
        if self.cache_dir:
            path = self.cache_dir / (hashlib.sha1(url.encode()).hexdigest() + ".html")
            if path.exists():
                text = path.read_text(encoding="utf-8")
                return text or None  # empty file = cached 404
        self.check_robots(url)
        try:
            html = self._get(url).decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            if exc.code != 404:
                raise
            html = ""
        if path:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(html, encoding="utf-8")
        return html or None

    def _cached(self, url: str) -> dict:
        path = None
        if self.cache_dir:
            path = self.cache_dir / (hashlib.sha1(url.encode()).hexdigest() + ".json")
            if path.exists():
                return json.loads(path.read_text(encoding="utf-8"))
        self.check_robots(url)
        raw = self._get(url)
        data = json.loads(raw)
        if "error" in data:
            raise RuntimeError(f"API error: {data['error']}")
        if path:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(data), encoding="utf-8")
        return data


# ---------------------------------------------------------------------------------------------
# Targets and storage
# ---------------------------------------------------------------------------------------------
def build_targets(conn: sqlite3.Connection, zone_names: Iterable[str], max_npcs: int = 40) -> list[Target]:
    """Zone/dungeon pages, their subzones, quest givers and notable NPCs for each named zone."""
    targets: list[Target] = []
    for name in zone_names:
        zone = conn.execute("SELECT * FROM zones WHERE name=? ORDER BY parent_area_id IS NOT NULL LIMIT 1",
                            (name,)).fetchone()
        if not zone:
            print(f"[wiki] unknown zone: {name}")
            continue
        area = zone["area_id"]
        is_dungeon = zone["instance_id"] is not None or conn.execute(
            "SELECT 1 FROM zones WHERE parent_area_id=? AND instance_id IS NOT NULL LIMIT 1", (area,)).fetchone()
        targets.append(Target("dungeon" if is_dungeon else "zone", str(area), name))
        for sub in conn.execute("SELECT area_id, name FROM zones WHERE parent_area_id=? AND name<>?", (area, name)):
            targets.append(Target("subzone", str(sub["area_id"]), sub["name"]))
        npcs = conn.execute(
            "SELECT npc_id, name FROM npcs WHERE zone_id=? AND (quest_starts_json<>'[]' OR rank IN (1,2,3,4)) "
            "ORDER BY rank DESC, quest_starts_json<>'[]' DESC, npc_id LIMIT ?", (area, max_npcs)).fetchall()
        for n in npcs:
            targets.append(Target("npc", str(n["npc_id"]), n["name"]))
    return targets


def store_pages(conn: sqlite3.Connection, targets: list[Target], pages: dict[str, Page],
                source_name: str = "warcraft.wiki.gg", quotes: bool = True) -> int:
    """Store lore for each target. NPC quotes (the wiki's copies of in-game speech) are kept only
    when `quotes` is True: public builds leave them out (D-29)."""
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    count = 0
    for t in targets:
        page = pages.get(t.page_title)
        if not page:
            continue
        clean = page.clean if page.clean is not None else clean_wikitext(page.wikitext)
        summary, full, said = lore_text(clean)
        if not (summary or full):
            continue
        conn.execute(
            "INSERT OR REPLACE INTO lore_entries(entity_type, entity_key, title, summary, full_text, source_url, "
            "source_name, license, retrieved_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (t.entity_type, t.entity_key, page.title, summary, full, page.url, source_name, LICENSE, now))
        if t.entity_type == "npc":
            conn.execute("UPDATE npcs SET lore_summary=COALESCE(?, lore_summary), "
                         "quotes_json=COALESCE(?, quotes_json) WHERE npc_id=?",
                         (summary or None, json.dumps(said) if said and quotes else None, int(t.entity_key)))
        count += 1
    conn.commit()
    return count
