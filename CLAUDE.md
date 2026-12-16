# CLAUDE.md

Claude Code–specific notes. [`AGENTS.md`](AGENTS.md) is the guide; Claude
Code loads only this file on its own, so it imports the guide here:

@AGENTS.md

## Pushing

Run `scripts/check.sh`, then commit and push to `main`. If you opened a PR
instead, merge it yourself once `check` is green.

## Configuration

| File | What it does |
|---|---|
| [`.claude/settings.json`](.claude/settings.json) | Pre-approves `check`, the test command, and read-only git. Blocks force-pushes and reading `.env` files. |
| [`.claude/hooks/session-start.sh`](.claude/hooks/session-start.sh) | In cloud sessions, installs dependencies at startup so `check` can run. |

## Skills

| Skill | When |
|---|---|
| [`ask-me`](.claude/skills/ask-me/SKILL.md) | The goal or scope is still fuzzy — interview to form intent. |
| [`grill-me`](.claude/skills/grill-me/SKILL.md) | A plan exists — stress-test it before building. |
