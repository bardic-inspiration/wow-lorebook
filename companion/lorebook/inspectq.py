"""The inspect query: the local model's one job (docs/lore-library.md "The inspect query").

When the cursor is on something the library can't name from the game alone (scenery with no
tooltip, or a name it doesn't file), the model is asked what it is, given the place, the name if
the game gave one, the screenshot crops if there is no name, and the things the library knows of
here. It answers with a small JSON object, held to a schema (llama-server turns `response_format`
into a grammar), which picks one of those things or says what kind of thing it is. It writes no
lore: the library does that.
"""
from __future__ import annotations

import json
import re

import numpy as np

from .library import FACETS, SUBJECT_KINDS, Entity, Query, default_facets

NONE = "none"
REPLY_TOKENS = 80
SYSTEM = ("You identify what a World of Warcraft player is pointing at, for a lore index. Answer with the JSON "
          "object only. Choose the subject from the list when it matches what is shown or named; otherwise "
          "choose \"none\" and say what kind of thing it is. Ignore health bars, nameplates, chat and action bars.")


def schema(candidates: list[Entity]) -> dict:
    return {
        "type": "object",
        "properties": {
            "subject": {"type": "string", "enum": [e.id for e in candidates] + [NONE]},
            "kind": {"type": "string", "enum": list(SUBJECT_KINDS)},
            "facets": {"type": "array", "items": {"type": "string", "enum": list(FACETS)},
                       "minItems": 1, "maxItems": 3},
            "what": {"type": "string", "maxLength": 60},
        },
        "required": ["subject", "kind", "facets", "what"],
        "additionalProperties": False,
    }


def response_format(candidates: list[Entity]) -> dict:
    return {"type": "json_schema", "json_schema": {"name": "inspect", "strict": True, "schema": schema(candidates)}}


def messages(place_label: str, name: str, candidates: list[Entity], tight: np.ndarray | None = None,
             wide: np.ndarray | None = None) -> list[dict]:
    """The query's messages. With a name the game gave, text only; without, the two crops."""
    listing = "\n".join(f"- {e.id}: {e.name} ({e.kind}). {e.summary}" for e in candidates) or "- (none known here)"
    facets = ", ".join(FACETS)
    user = (f"Place: {place_label}\n"
            + (f"The game names it: {name}\n" if name else "")
            + f"Things known here:\n{listing}\n\n"
            + ("What is it?" if name else
               "The first image is a close crop centred on what the player points at; the second shows the "
               "wider view. What is the player pointing at?")
            + f" Facets are the angles of lore that would interest them most, from: {facets}. "
              "'what' is a few plain words on what it is.")
    content: str | list[dict] = user
    if not name and tight is not None:
        from .llm import image_part
        content = [{"type": "text", "text": user}, image_part(tight, 768)]
        if wide is not None:
            content.append(image_part(wide, 1024))
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": content}]


def parse(text: str, candidates: list[Entity]) -> Query:
    """The reply as a Query. Lenient: takes the first JSON object in the text and drops anything
    outside the schema, so a server that ignores the grammar still gives something usable."""
    m = re.search(r"\{.*\}", text or "", re.S)
    try:
        data = json.loads(m.group(0)) if m else {}
    except ValueError:
        data = {}
    if not isinstance(data, dict):
        data = {}
    ids = {e.id: e for e in candidates}
    subject = data.get("subject")
    entity = subject if subject in ids else None
    kind = data.get("kind") if data.get("kind") in SUBJECT_KINDS else None
    if entity and not kind:
        kind = next((k for k, kinds in SUBJECT_KINDS.items() if ids[entity].kind in kinds), None)
    raw = data.get("facets") if isinstance(data.get("facets"), list) else []
    facets = tuple(dict.fromkeys(f for f in raw if f in FACETS))[:3] or default_facets(kind)
    what = str(data.get("what") or "").strip()[:60]
    return Query(entity, kind, facets, what)
