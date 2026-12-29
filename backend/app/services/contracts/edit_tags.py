"""Which text an edit was made from (a lost update, RFC 9110 section 13.1).

A form that sends a whole document back says the tag of the text it opened
with; when the document's text has another tag now, someone saved meanwhile
and the edit is refused instead of replacing their work. The tag covers only
what the form edits: an answer to a question does not refuse an edit that
keeps it. It names a text, it is evidence of nothing.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import Any

SPECIFICATION = ("title", "summary", "requirements", "quality", "constraints")
ARCHITECTURE = (
    "title",
    "overview",
    "modules",
    "interfaces",
    "decisions",
    "conventions",
)


def tag(content: Mapping[str, Any], parts: tuple[str, ...]) -> str:
    """A short name of what *content* says in *parts*."""
    text = json.dumps([content.get(part) for part in parts], sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def is_stale(made_from: str | None, current: str) -> bool:
    """Whether an edit made from *made_from* would replace a text it did not
    see. An API client that names none keeps its last write, as before."""
    return made_from is not None and made_from != current
