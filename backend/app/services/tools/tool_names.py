"""Tool names: the one a call means, and the reply when it names none offered.

Tools are offered as ``<server>__<tool>``. A model often drops the server
prefix or uses a tool's common alias; ``resolve_tool_name`` sends such a call
to the one offered tool it plainly means, and ``unknown_tool_note`` answers a
call that names no offered tool with the nearest name and every offered one.
Moved out of ``mcp_tools`` (which re-exports them) to keep it under the size
limit (issue #934).
"""

from __future__ import annotations

import difflib
from typing import Any

TOOL_NAME_SEP = "__"


# Names models use for an offered tool under its own name (``workspace__search``
# called ``grep``): read only when the call names no offered tool.
TOOL_ALIASES = {
    "grep": "search",
    "read_file": "read",
    "cat": "read",
    "ls": "list",
    "list_files": "list",
}


def resolve_tool_name(name: str, offered: Any) -> str:
    """*name* when it is offered; else the one offered tool it plainly means.

    A model often drops the server prefix (``read`` for ``workspace__read``),
    keeps it on a tool's common alias (``workspace__grep``) or both. When
    exactly one offered name has that tool part, the call goes to it instead
    of costing a round on "unknown tool"; otherwise *name* comes back
    unchanged and the caller answers with ``unknown_tool_note``.
    """
    names = [str(n) for n in offered or []]
    if name in names:
        return name
    part = str(name or "").strip().rpartition(TOOL_NAME_SEP)[2]
    part = TOOL_ALIASES.get(part, part)
    if not part:
        return name
    matches = [n for n in names if n.partition(TOOL_NAME_SEP)[2] == part]
    return matches[0] if len(matches) == 1 else name


def call_name(function: dict[str, Any], offered: Any) -> tuple[str, str]:
    """The name a tool call asked for and the offered name it goes to."""
    requested = str(function.get("name") or "")
    return requested, resolve_tool_name(requested, offered)


def unknown_tool_note(name: str, offered: Any) -> str:
    """The reply to a call of a tool that is not offered: the name it used
    (or that it named none), the nearest offered name and every offered name,
    so the model can call the right one next round."""
    names = sorted(str(n) for n in offered or [])
    asked = str(name or "").strip()[:100]
    near = [n for n in names if asked and n.endswith(TOOL_NAME_SEP + asked)]
    near = near or difflib.get_close_matches(asked, names, n=1, cutoff=0.6)
    what = f"Unknown tool {asked!r}." if asked else "The call named no tool."
    hint = f" Did you mean {near[0]}?" if near else ""
    return (
        f"{what}{hint} Call a tool by its exact name: "
        + (", ".join(names) or "none is offered")
        + "."
    )
