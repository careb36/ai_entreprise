"""Which text a person read before they saved or approved it (a lost update,
RFC 9110 section 13.1).

A form that sends a whole document back says the tag of the text it opened
with; when the document's text has another tag now, someone saved meanwhile
and the edit is refused instead of replacing their work. The edit's tag covers
only what the form edits: an answer to a question does not refuse an edit that
keeps it.

An approval says the tag of what the person read, answers included: an
approval holds for a text, not for whatever the draft says when it arrives.

A form over what is not there yet (a wiki page being created, a section nobody
filled) opened with ``NOTHING``.

A tag names a text; it is evidence of nothing.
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
ANSWERS = ("questions",)
WIKI_PAGE = ("title", "body")
# The tag of a text nobody has written yet, or that was taken back.
NOTHING = "none"


def tag(content: Mapping[str, Any], parts: tuple[str, ...]) -> str:
    """A short name of what *content* says in *parts*."""
    text = json.dumps([content.get(part) for part in parts], sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def is_stale(read: str | None, current: str) -> bool:
    """Whether the text a person read is not the one there is now. An API
    client that names none is taken at its word, as before."""
    return read is not None and read != current
