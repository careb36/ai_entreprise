"""Definitions, references and hover from a language server: ``workspace.related``
with ``lookup.source: "lsp"`` (PROTOCOL.md §5.16, issue #893).

``code_lookup`` answers from the code graph's names, which cannot tell which
of several definitions of a common name a call reaches. When the person
running the daemon configured a language server for the file's language
(``lsp_server``), this module asks it instead, at a position in one file of
the project: the line the request names (1-based) and the column of ``name``
on it (or the request's ``column``, 1-based UTF-16); without a line, the
line that defines ``name`` in the file, else the first line that names it.

Request ``lookup``: ``{"source": "lsp", "kind": "definition" | "references" |
"hover", "path", "name"?, "line"?, "column"?}`` (``name`` or ``line``
needed). Reply ``lookup``: ``kind``, ``source``, ``state`` (``ok``,
``not_configured``, ``unsupported_language``, ``no_file``, ``no_symbol``,
``unsupported``, ``busy``, ``timeout``, ``unavailable``, ``server_error``,
``error``, ``refused``), ``reason``, ``server`` (the executable's name),
``path``, ``path_found``, ``name``, ``line``, ``column``, ``locations``
(``path``, ``sha256``, ``line``, ``column``, ``end_line``, ``end_column``,
``snippet``), ``dropped``, ``more``, ``hover``, ``hover_truncated``, and
empty ``definitions`` and ``references``. Every state but ``ok`` tells the
backend to answer from the graph instead; a malformed request is a 400.

What leaves the machine: project-relative paths, line ranges, the sha256 of
each file named, one line of each (at most ``SNIPPET_CHARS``) and the hover
text (at most ``HOVER_CHARS``). A location outside the project (a symlink
followed out of it included), in a folder a listing skips or a hidden one,
or in a file that may hold secrets is dropped and counted, never shown. The
queried file obeys the same rules, is read whole (at most ``MAX_FILE_BYTES``,
UTF-8) and handed to the server as it is on disk. This is context for the
model, never evidence.
"""

from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import unquote, urlparse
from urllib.request import url2pathname

import code_graph
import lsp_server
import lsp_wire
import workspace_read

KINDS = ("definition", "references", "hover")
DEFAULT_FILES = 20
MAX_FILES = 30
MAX_NAME = 200
MAX_LINE = 1_000_000
MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_LOCATIONS_READ = 500
SNIPPET_CHARS = 200
HOVER_CHARS = 2000
_IDENTIFIER = re.compile(r"^[A-Za-z_$][\w$]*$")
# The protocol's line breaks; ``str.splitlines`` also splits at form feeds
# and Unicode separators, which would shift the lines a server counts.
_LINE_BREAK = re.compile(r"\r\n|\r|\n")
_DEFINES = (
    r"^\s*(?:async\s+def|def|class)\s+{name}\b",
    r"\b(?:function\*?|class|interface|type|enum|const|let|var)\s+{name}\b",
)


def _number(lookup: Dict[str, Any], key: str) -> Optional[int]:
    value = lookup.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= MAX_LINE:
        raise workspace_read.ReadError(400, f"lookup.{key} must be a positive number.")
    return value


def _request(lookup: Dict[str, Any], data: Dict[str, Any]) -> Tuple[str, str, str, Optional[int], Optional[int], int]:
    kind = lookup.get("kind")
    if kind not in KINDS:
        raise workspace_read.ReadError(400, "lookup.kind must be definition, references or hover.")
    name = lookup.get("name")
    name = name.strip() if isinstance(name, str) else ""
    if name and (len(name) > MAX_NAME or not _IDENTIFIER.match(name)):
        raise workspace_read.ReadError(400, "lookup.name must be one identifier.")
    raw = lookup.get("path")
    path = code_graph._normalize(raw) if isinstance(raw, str) else ""
    if not path or path.endswith("/"):
        raise workspace_read.ReadError(400, "lookup.path must be a file inside the project.")
    line, column = _number(lookup, "line"), _number(lookup, "column")
    if not (name or line):
        raise workspace_read.ReadError(400, "A language-server lookup needs a name or a line.")
    if column and not line:
        raise workspace_read.ReadError(400, "lookup.column needs lookup.line.")
    try:
        max_files = int(data.get("max_files") or DEFAULT_FILES)
    except (TypeError, ValueError):
        raise workspace_read.ReadError(400, "max_files must be a number.") from None
    return kind, name, path, line, column, max(1, min(max_files, MAX_FILES))


def _readable(root: Path, resolved: Path) -> bool:
    """Inside the project, not in a skipped or hidden folder, not a hidden
    file, not a file that may hold secrets, and a regular file."""
    try:
        parts = resolved.relative_to(root).parts
    except ValueError:
        return False
    if any(p in workspace_read.SKIP_DIRS or p.startswith(".") for p in parts):
        return False
    return not workspace_read.is_sensitive(root, resolved) and resolved.is_file()


def _read(root: Path, resolved: Path) -> Optional[Tuple[str, str]]:
    """(text, sha256) of a readable file within the size bound, UTF-8; else ``None``."""
    try:
        if resolved.stat().st_size > MAX_FILE_BYTES:
            return None
        raw = resolved.read_bytes()
        return raw.decode("utf-8"), hashlib.sha256(raw).hexdigest()
    except (OSError, UnicodeDecodeError):
        return None


def _lines(text: str) -> List[str]:
    lines = _LINE_BREAK.split(text)
    return lines[:-1] if lines and lines[-1] == "" else lines


def _utf16(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def _from_utf16(text: str, units: int) -> int:
    """The character index of a UTF-16 offset in *text*."""
    count = 0
    for index, char in enumerate(text):
        if count >= units:
            return index
        count += 2 if ord(char) > 0xFFFF else 1
    return len(text)


def _position(lines: List[str], name: str, line: Optional[int], column: Optional[int]) -> Optional[Tuple[int, int]]:
    """The 0-based line and UTF-16 character to ask at, or ``None`` when *name* is not there."""
    if line is not None:
        if line > len(lines):
            raise workspace_read.ReadError(400, f"lookup.line {line} is past the end of the file ({len(lines)} lines).")
        text = lines[line - 1]
        if column is not None:
            return line - 1, column - 1
        if not name:
            return line - 1, _utf16(text[: len(text) - len(text.lstrip())])
        found = re.search(r"(?<![\w$])" + re.escape(name) + r"(?![\w$])", text)
        return (line - 1, _utf16(text[: found.start()])) if found else None
    word = r"(?<![\w$])" + re.escape(name) + r"(?![\w$])"
    for rule in (*(r.format(name=re.escape(name)) for r in _DEFINES), word):
        for index, text in enumerate(lines):
            if re.search(rule, text):
                found = re.search(word, text)
                if found:
                    return index, _utf16(text[: found.start()])
    return None


def _project_path(root: Path, uri: Any) -> Optional[Tuple[str, Path]]:
    """A ``file:`` URI the server named, as a project-relative path, when the rules allow it."""
    parsed = urlparse(uri) if isinstance(uri, str) else None
    if parsed is None or parsed.scheme != "file" or parsed.netloc not in ("", "localhost"):
        return None
    local = url2pathname(unquote(parsed.path))
    if not os.path.isabs(local):
        return None
    resolved = Path(os.path.realpath(local))
    if not _readable(root, resolved):
        return None
    return resolved.relative_to(root).as_posix(), resolved


def _locations(root: Path, payload: Any, max_files: int) -> Tuple[List[Dict[str, Any]], int, int]:
    """The rows to show, how many were dropped by the rules, how many more there are."""
    rows: Dict[Tuple[str, int, int], Dict[str, Any]] = {}
    dropped = 0
    files: Dict[Path, Optional[Tuple[List[str], str]]] = {}
    for loc in lsp_wire.locations(payload)[:MAX_LOCATIONS_READ]:
        found = _project_path(root, loc["uri"])
        if found is None:
            dropped += 1
            continue
        relative, resolved = found
        if resolved not in files:
            read = _read(root, resolved)
            files[resolved] = (_lines(read[0]), read[1]) if read else None
        content = files[resolved]
        if content is None:
            dropped += 1
            continue
        lines, digest = content
        start, end = loc["range"]["start"], loc["range"]["end"]
        text = lines[start["line"]] if start["line"] < len(lines) else ""
        end_text = lines[end["line"]] if end["line"] < len(lines) else ""
        row = {
            "path": relative, "sha256": digest,
            "line": start["line"] + 1, "column": _from_utf16(text, start["character"]) + 1,
            "end_line": end["line"] + 1, "end_column": _from_utf16(end_text, end["character"]) + 1,
            "snippet": text.strip()[:SNIPPET_CHARS],
        }
        rows.setdefault((relative, row["line"], row["column"]), row)
    ordered = sorted(rows.values(), key=lambda r: (r["path"], r["line"], r["column"]))
    return ordered[:max_files], dropped, max(0, len(ordered) - max_files)


def _not_served(result: Dict[str, Any], state: str, reason: str) -> Dict[str, Any]:
    result.update(state=state, reason=reason)
    return result


def _answer(root: Path, kind: str, name: str, path: str, line: Optional[int], column: Optional[int],
            max_files: int, result: Dict[str, Any]) -> Dict[str, Any]:
    config = lsp_server.settings()
    if not config["servers"]:
        reason = "; ".join(config["problems"]) or "no language server is configured on this machine"
        return _not_served(result, "not_configured", reason)
    spec, language_id = lsp_server.server_for(config, path)
    if spec is None:
        return _not_served(result, "unsupported_language", f"no language server is configured for {Path(path).suffix or 'this file'}")
    result["server"] = spec["name"]
    target = workspace_read._target(root, path, lambda r, p: Path(r) / p).resolve()
    if workspace_read.is_sensitive(root, target):
        raise workspace_read.ReadError(403, "A file that may hold secrets is never read.")
    read = _read(root, target) if _readable(root, target) else None
    result["path_found"] = read is not None
    if read is None:
        return _not_served(result, "no_file", f"{path} is not a UTF-8 source file the daemon reads (at most {MAX_FILE_BYTES} bytes)")
    text, _digest = read
    position = _position(_lines(text), name, line, column)
    if position is None:
        where = f" on line {line}" if line else ""
        return _not_served(result, "no_symbol", f"`{name}` is not in {path}{where}")
    result["line"], result["column"] = position[0] + 1, position[1] + 1
    try:
        server = lsp_server.instance(spec, root, config["confine"])
        timeout = lsp_server._bound("request_seconds")
        if not server.lock.acquire(timeout=timeout):
            return _not_served(result, "busy", "the language server is answering another lookup")
        try:
            at = {"line": position[0], "character": position[1]}
            asked = server.query(kind, target.as_uri(), language_id, text, at, timeout)
            hover = asked if kind == "hover" else None
            if kind == "definition" and lsp_wire.supports(server.caps or {}, "hover"):
                hover = server.query("hover", target.as_uri(), language_id, text, at, timeout)
        finally:
            server.lock.release()
        if kind != "hover":
            result["locations"], result["dropped"], result["more"] = _locations(root, asked, max_files)
        hover_text = lsp_wire.hover(hover)
    except lsp_server.Unavailable as exc:
        return _not_served(result, exc.state, exc.message)
    except lsp_wire.LspError as exc:
        return _not_served(result, "error", exc.message)
    if hover_text:
        result["hover"] = hover_text[:HOVER_CHARS]
        result["hover_truncated"] = len(hover_text) > HOVER_CHARS
    result.update(state="ok", reason=None)
    return result


def lookup(workspace_path: str, data: Dict[str, Any]) -> Dict[str, Any]:
    """The reply to ``workspace.related`` whose ``lookup.source`` is ``lsp``."""
    root = workspace_read._root(workspace_path)
    kind, name, path, line, column, max_files = _request(data.get("lookup") or {}, data)
    result: Dict[str, Any] = {
        "kind": kind, "source": "lsp", "state": None, "reason": None, "server": None,
        "name": name or None, "path": path, "path_found": None, "line": line, "column": column,
        "locations": [], "dropped": 0, "more": 0, "hover": None, "hover_truncated": False,
        "definitions": [], "references": [],
    }
    return {
        "files": [], "partial": False, "seeds_matched": [], "seeds_unmatched": [],
        "lookup": _answer(root, kind, name, path, line, column, max_files, result),
    }
