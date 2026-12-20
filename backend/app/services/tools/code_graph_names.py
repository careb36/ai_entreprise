"""The names a task mentions, resolved to the files that define them (#438).

The seventh slice of the code knowledge graph
(``docs/design/code-graph-context.md``, "Names as seeds"). A task's title and
description often name the code they are about by its identifiers
(``prompt_weight``, ``PromptWeight``, `` `summarize` ``) or by a bare file
name (``prompt_weight.py``) rather than by a project-relative path, and the
daemon matches seeds by path only, so such a task started from nothing.

Here those names become seeds through the stored graph of the project folder
(``code_graph_store``): an identifier gives the one file that defines it, a
bare file name the one stored file that has it. A name defined by more than
one file, or a file name more than one folder holds, gives nothing and is
counted as ambiguous: the section would otherwise start from files the task
does not mean (Aider's repository map weighs the mentioned identifiers up
without choosing among their definers; here a seed must be one file).

What the names are is the task text's claim (the PO's or a person's); what
they resolve to is the daemon's parse, as stored. Neither is evidence: the
seeds only choose where the related code starts. Nothing here asks the
daemon; with no store, or nothing stored for the folder, there are no name
seeds and the section is what it was.
"""

from __future__ import annotations

import logging
import re
from typing import Any

logger = logging.getLogger("fabrique-task-worker")

MAX_NAMES = 20
MIN_LENGTH = 3
# A quoted span (`` `like.this()` ``), and the identifiers that read as code
# outside quotes: snake_case with an underscore, or CamelCase with two humps.
_QUOTED = re.compile(r"`([^`\n]{1,120})`")
_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_CODE_WORD = re.compile(
    r"(?<![\w./-])(?:_*[a-z][a-z0-9]*(?:_[a-z0-9]+)+|[A-Z][a-z0-9]+(?:[A-Z][a-z0-9]+)+)(?![\w/-])"
)
_FILE_NAME = re.compile(r"^[\w\-]+\.[A-Za-z0-9]{1,8}$")


def task_names(text: str) -> list[str]:
    """The identifiers *text* names, in order, at most ``MAX_NAMES``: the
    last identifier of each quoted span that is not a path (`` `a.b()` `` is
    ``b``), then the snake_case and CamelCase words outside quotes."""
    names: list[str] = []

    def add(name: str) -> None:
        if len(name) >= MIN_LENGTH and name not in names:
            names.append(name)

    for quoted in _QUOTED.findall(text or ""):
        if "/" in quoted or _FILE_NAME.match(quoted.strip()):
            continue
        found = _IDENTIFIER.findall(quoted)
        if found:
            add(found[-1])
    for match in _CODE_WORD.finditer(_QUOTED.sub(" ", text or "")):
        add(match.group(0))
    return names[:MAX_NAMES]


def bare_files(paths: list[str]) -> list[str]:
    """The file names among *paths* (the task text's) with no folder."""
    return [p for p in paths if "/" not in p and _FILE_NAME.match(p)]


def resolve(
    store: Any, company_id: int, root: str, names: list[str], files: list[str]
) -> tuple[list[str], dict[str, Any]]:
    """The stored files *names* and the bare *files* name, one each or none,
    and what was found: ``names``, ``files``, how many ``resolved``, were
    ``ambiguous`` (more than one candidate) or ``unknown`` (none)."""
    found = {"names": len(names), "files": len(files), "resolved": 0}
    found.update(ambiguous=0, unknown=0)
    known = store.known(company_id, root) if names or files else {}
    if not known:
        return [], {**found, "stored": False}
    by_name: dict[str, set[str]] = {}
    for path in known:
        by_name.setdefault(path.rsplit("/", 1)[-1], set()).add(path)
    definers: dict[str, set[str]] = {}
    for path, name in store.definers(company_id, root, names) if names else []:
        definers.setdefault(name, set()).add(path)
    seeds: list[str] = []
    for candidates in [definers.get(n, set()) for n in names] + [
        by_name.get(f, set()) for f in files
    ]:
        if len(candidates) == 1:
            found["resolved"] += 1
            path = next(iter(candidates))
            if path not in seeds:
                seeds.append(path)
        else:
            found["ambiguous" if candidates else "unknown"] += 1
    return seeds, {**found, "stored": True}


def seeds(
    store: Any, company_id: int, root: str | None, text: str, paths: list[str]
) -> tuple[list[str], dict[str, Any]]:
    """The seeds the task's *text* names by identifier and its bare file
    *paths* by name, from *store* for the folder *root*, with what was found;
    ``[]`` without a store, a folder or anything to resolve, or on a failure
    (logged; the section then starts from its other seeds)."""
    names, files = task_names(text), bare_files(paths)
    if store is None or not root or not (names or files):
        return [], {"names": len(names), "files": len(files), "stored": False}
    try:
        return resolve(store, company_id, root, names, files)
    except Exception as exc:  # The other seeds still hold.
        logger.info("No name seeds for %s: %s", root, exc, exc_info=True)
        return [], {"names": len(names), "files": len(files), "error": True}
