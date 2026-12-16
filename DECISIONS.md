# Decisions

A log of the decisions this project has acted on, and why. Each entry is
added by the PR that acted on it. Newest first. How and when to add one:
[`AGENTS.md`](AGENTS.md) "Recording decisions".

<!-- Entry format — copy for each new decision, numbering upward:

## D-1 — Short name of the decision

`YYYY-MM-DD` · #PR · Accepted   (or: Superseded by D-n)

**Decision:** What was chosen, in a sentence or two.

**Why:** The reason — the constraint, goal, or evidence that settled it.

**Considered:** The alternatives, and why each lost. Omit if there were none.
-->

## D-14 — Commit straight to `main`

`2026-12-16` · direct commit · Accepted

**Decision:** Changes commit directly to `main` after a local green `check`.
PRs are optional, and the agent merges its own. The PR template is removed.

**Why:** The developer asked to keep the process lite for a one-developer,
one-agent repo; a PR per change added steps with no reviewer to read them.

**Considered:** Squash-merged PRs with a required CI check (D-13), dropped as
too heavy for now.

## D-13 — Adopt the lite repo template

`2026-12-16` · #1 · Partly superseded by D-14

**Decision:** The repo follows the lite template (`AGENTS.md`, `SPEC.md`,
`DECISIONS.md`, one `check` gate in CI, squash-merged PRs). The template's own
build decisions were cleared from this log. `docs/PLAN.md` was folded into
`SPEC.md`, and the protocol moved to `docs/spec/protocol.md`.

**Why:** One home per fact: the spec holds the design, this log holds the
reasons, and the README holds setup and use.

## D-12 — `check` runs the Lua addon tests and the companion's pytest suite

`2026-12-16` · #1 · Accepted

**Decision:** `scripts/check.sh` runs `addon/tests/test_addon.lua` under Lua
5.1, then `pytest` in `companion/` headless (`QT_QPA_PLATFORM=offscreen`). It
fails if no Lua interpreter is found, so the Lua → pixels → Python round-trip
test never silently skips. CI installs Lua 5.1 and the system libraries Qt
needs, then runs `check`.

**Why:** Both halves of the protocol must be tested together, and local and CI
should run the same command.

**Considered:** Adding a linter and type checker now. Deferred: the stack has
none configured, and adding one would mean a large reformatting change.

## D-11 — Generated data stays out of git; the database ships as a release asset

`2026-12-16` · #1 · Accepted

**Decision:** Git holds the scripts and the small hand-written seed
(`data/seed/`). `data/build/` (about 14 MB of JSONL), `data/wiki-cache/`
(scraped HTML) and `data/lorebook.sqlite` (about 9 MB) are ignored. The built
database is attached to a GitHub release, and the README says how to rebuild
it.

**Why:** The build outputs are large, binary or regenerated wholesale, so they
bloat history. Scraped wiki HTML shouldn't be redistributed as-is. A release
asset still saves players a rebuild that needs bash, git, Lua and a slow,
polite scrape.

**Considered:** Committing the database (history grows with every rebuild);
Git LFS (extra setup for one file).

## D-10 — Synthetic subzones for dungeon rooms Questie lacks

`2026-12-16` · #1 · Accepted

**Decision:** Dungeon rooms missing from Questie's zone data (for example
Moonshrine Ruins in Blackfathom Deeps) are added as synthetic subzones.

**Why:** The strip carries a hash of the subzone name; without a matching row,
Location in those rooms would fall back to the whole instance.

## D-9 — Secret values become 0 plus a flag

`2026-12-16` · #1 · Accepted

**Decision:** Before reading a unit value, the addon checks `issecretvalue` /
`canaccessvalue`. A secret target sends NPC ID 0 and the `target hidden` flag,
and NPC mode says it can't make out who that is.

**Why:** Forever hides some unit identities (for example in combat); touching a
secret value errors, and guessing would be wrong.

## D-8 — Automatic Location is throttled per subzone change

`2026-12-16` · #1 · Accepted

**Decision:** Entering a new subzone fires Location at most once every 90
seconds (`auto_location_cooldown`); an explicit request in the same subzone
always runs. `/lore auto` toggles it.

**Why:** Riding through several subzones shouldn't queue a narration for each.

## D-7 — Local llama.cpp through its OpenAI-compatible API

`2026-12-16` · #1 · Accepted

**Decision:** The companion talks to `llama-server` over the OpenAI-compatible
chat API with streaming, one endpoint for text (port 8080) and one for vision
(8081). One VLM can serve both.

**Why:** Runs on the player's own GPU with no account or cost, and the same API
works with other local servers.

## D-6 — Wiki lore from article pages, not the MediaWiki API

`2026-12-16` · #1 · Accepted

**Decision:** The scraper reads `warcraft.wiki.gg/wiki/<Title>` article pages,
waits 1.5 s between requests, caches every page, and keeps each entry's URL.
Its robots.txt parser merges every `*` group. Sections about later expansions
are dropped, and seed lore is removed wherever a wiki page exists.

**Why:** The wiki's robots.txt disallows `/api.php` for all agents but allows
article pages (Python's stdlib parser reads only the first `*` group, so it
missed rules). Its Content-Signal says `ai-train=no, use=reference`; the
project only looks lore up at play time. Forever's world is Classic-era.

**Considered:** The MediaWiki API (cleaner, but disallowed); kept behind
`--wiki-mode api` for wikis that allow it.

## D-5 — Quest and NPC data from QuestieDB's Forever export

`2026-12-16` · #1 · Accepted

**Decision:** Quests, NPCs, items, objects and zones come from QuestieDB's
`tools/export-forever.lua --include-authored`, at revisions pinned in
`scripts/fetch_sources.sh`.

**Why:** It is the maintained source of Forever data, including Forever's
changed map frames (Redridge is one of the zones whose frame moved). Pinning
makes builds reproducible. The data is GPL-3.0, so derived files are treated
as GPL-3.0 when shared.

## D-4 — Subzones matched by a CRC of their English name (English clients only)

`2026-12-16` · #1 · Accepted

**Decision:** The strip carries CRC-32 of `GetSubZoneText()`, and the database
stores CRC-32 of English subzone names. v1 supports English clients only.

**Why:** Classic-era clients expose no stable subzone ID to addons, and four
bytes fit any name. Localized names can be added to the database later without
changing the protocol.

## D-3 — An 87-byte frame with 3-byte quest IDs, a version and a CRC-16

`2026-12-16` · #1 · Accepted

**Decision:** The frame is 87 bytes (29 cells): 20 quest slots of 3 bytes each,
a version nibble with flags, and CRC-16/CCITT-FALSE over the rest.

**Why:** Forever quest IDs go above 65,535 (for example 97279), so 2-byte slots
don't fit. The version byte lets the format change later, and the checksum
makes the reader reject torn or colour-shifted frames instead of misreading
them.

**Considered:** The original brief's 64-byte frame with 2-byte quest IDs and
no checksum.

## D-2 — Addon-to-companion channel is a pixel strip

`2026-12-16` · #1 · Accepted

**Decision:** The addon draws its state as solid colour cells in a screen
corner (configurable corner and cell size 1-4 px), and the companion reads them
from a screen capture.

**Why:** WoW addons can't write files at runtime or open sockets; reading
pixels needs no game memory access or injected code.

## D-1 — Target WoW Forever, also load on Classic Era

`2026-12-16` · #1 · Accepted

**Decision:** The addon targets WoW Forever (interface 16001) and also loads on
Classic Era (11508), feature-detecting each API.

**Why:** Forever is the client Reif plays. Its content is Classic-era, but it
exposes modern API namespaces (`C_QuestLog`, `C_Map`, secret values), so
feature detection keeps one addon for both.
