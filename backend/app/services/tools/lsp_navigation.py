"""A language server's answer for ``workspace__definition`` and ``workspace__references`` (issue #893).

The code graph (``vscode-daemon/code_lookup.py``) matches names: for a
common one it cannot tell which definition a call reaches, and it never
follows an import alias. When the person running the daemon configured a
language server for the file's language, the daemon announces the ``lsp``
feature on ``workspace.related`` and answers ``lookup.source: "lsp"`` from
it (``vscode-daemon/lsp_lookup.py``, PROTOCOL.md §5.16). ``ask`` sends that
request when the tool names a ``path`` (and a ``name`` or a ``line``); the
answer it returns says the language server gave it. Any other outcome (no
announcement, no server for the language, the name not in the file, a
timeout, an error) returns ``None`` with the reason, and
``workspace_navigation`` answers from the graph as before, saying so.

Either way the text is context for the model, never evidence: the files it
names, with the sha256 the daemon read and the source, are recorded on the
turn (``extra``) as what was looked at. Locations outside the project, in a
folder a listing skips or in a file that may hold secrets are dropped by the
daemon; the text counts them. Snippets and hover text are redacted
(``context_read.redact_secrets``) before a model sees them.

The idea of answering navigation from a configured language server, with a
closed set of read-only operations and a cursor position, is DeepSeek
Harness's ``packages/lsp`` (MIT, Copyright (c) 2026 DeepSeek); the code here
is La Fabrique's.
"""

from __future__ import annotations

from typing import Any

from services.evidence.context_read import redact_secrets
from services.workspace import daemon_liveness

SUBJECT = "workspace.related"
FEATURE = "lsp"
TIMEOUT_SECONDS = 45.0
MAX_FILES = 20
HOVER_SHOWN = 1200


def offered() -> bool:
    """Whether every daemon heard announces ``lsp`` on ``workspace.related``."""
    return daemon_liveness.announces(SUBJECT, FEATURE) is True


def _short(digest: Any) -> str:
    return str(digest or "")[:12]


def _rows(lookup: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        r
        for r in lookup.get("locations") or []
        if isinstance(r, dict) and isinstance(r.get("path"), str)
    ]


def _text(tool: str, name: str, path: str, lookup: dict[str, Any]) -> str:
    where = f"{path}:{lookup.get('line')}:{lookup.get('column')}"
    what = f"`{name}` at {where}" if name else where
    source = f"(source: the language server {lookup.get('server') or '?'} on the daemon's machine, files on disk now)"
    rows = _rows(lookup)
    if tool == "definition":
        head = (
            f"Definitions of {what} {source}:"
            if rows
            else f"No definition of {what} in the project {source}."
        )
    else:
        head = (
            f"References to {what}, the declaration included {source}:"
            if rows
            else f"No reference to {what} in the project {source}."
        )
    lines = [head]
    for row in rows:
        lines.append(
            f"- {row['path']}:{row.get('line')}:{row.get('column')}  {row.get('snippet') or ''}  [sha256 {_short(row.get('sha256'))}]"
        )
    if lookup.get("more"):
        lines.append(f"[{lookup['more']} more locations not shown]")
    if lookup.get("dropped"):
        lines.append(
            f"[{lookup['dropped']} locations outside the project, or in files the daemon does not show, left out]"
        )
    hover = lookup.get("hover")
    if isinstance(hover, str) and hover.strip():
        cut = hover[:HOVER_SHOWN]
        more = (
            " […]" if len(hover) > HOVER_SHOWN or lookup.get("hover_truncated") else ""
        )
        lines.append(f"Hover at {where}:\n{cut}{more}")
    return redact_secrets(tool, "\n".join(lines))


def ask(
    box: Any, tool: str, name: str, path: str, line: int | None, extra: dict[str, Any]
) -> tuple[str | None, str | None]:
    """``(text, None)`` from the language server, or ``(None, reason)`` to fall back."""
    if not getattr(box, "lsp", False):
        return None, None
    if not path or not (name or line):
        return None, "the language server needs `path` and a `name` or `line`"
    lookup_request: dict[str, Any] = {"source": "lsp", "kind": tool, "path": path}
    if name:
        lookup_request["name"] = name
    if line:
        lookup_request["line"] = line
    try:
        reply = box.requester(
            SUBJECT,
            {
                "workspace_root": box.workspace_root,
                "seeds": [],
                "lookup": lookup_request,
                "max_files": MAX_FILES,
            },
            TIMEOUT_SECONDS,
        )
    except Exception as exc:  # noqa: BLE001 - Any failure falls back to the graph, with its reason.
        return (
            None,
            f"the daemon did not answer the language-server lookup: {str(exc)[:160]}",
        )
    lookup = reply.get("lookup") if isinstance(reply, dict) else None
    if (
        not isinstance(lookup, dict)
        or lookup.get("source") != "lsp"
        or lookup.get("kind") != tool
    ):
        return None, "the daemon did not answer from a language server"
    if lookup.get("state") != "ok":
        return (
            None,
            f"{lookup.get('state') or 'not served'}: {str(lookup.get('reason') or '')[:200]}",
        )
    extra.update(
        source="lsp",
        server=lookup.get("server"),
        files=[
            {k: r.get(k) for k in ("path", "sha256", "line")}
            for r in _rows(lookup)[:MAX_FILES]
        ],
        more=lookup.get("more") or 0,
        dropped=lookup.get("dropped") or 0,
        partial=False,
    )
    return _text(tool, name, path, lookup), None
