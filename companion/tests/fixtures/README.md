# Test fixtures

Game states and the data slice the resolution tests run on (`tests/test_fixtures.py`).

- `game_states.json`: game states for every zone in `data/seed/coverage.json` and what each should
  resolve to. Add a case whenever a zone joins the coverage list; a test fails until you do.
- `world_slice/`: the zone and NPC rows those cases need, cut from `data/build/` by
  `python scripts/make_fixture_slice.py`. Re-run it after adding cases or zones. It is derived from
  QuestieDB data and so is GPL-3.0, like `data/build/` (see the README's "Licences and terms").
