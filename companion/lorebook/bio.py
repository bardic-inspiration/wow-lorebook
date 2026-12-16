"""Character bio (bio.md): a free-form Markdown file the player edits; it is added to every prompt."""
from __future__ import annotations

from pathlib import Path

TEMPLATE = """# My character

Name:
Race and class:
Home:

## Who they are
Write a few lines about your character's past, temperament and goals. The narrator uses this to
colour descriptions and to keep NPC conversations in character.

## Voice
How should the narrator address you? (second person, terse, poetic, ...)
"""

MAX_CHARS = 2500


def load(path: str | Path) -> str:
    p = Path(path)
    if not p.exists():
        return ""
    return p.read_text(encoding="utf-8")


def save(path: str | Path, text: str) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(p)


def ensure(path: str | Path) -> str:
    """Create the bio from the template if it does not exist; return its text."""
    if not Path(path).exists():
        save(path, TEMPLATE)
    return load(path)


def for_prompt(text: str) -> str:
    """The bio as prompt context: empty if it is still the untouched template, trimmed if long."""
    if not text.strip() or text.strip() == TEMPLATE.strip():
        return ""
    return text.strip()[:MAX_CHARS]
