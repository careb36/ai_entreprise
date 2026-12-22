"""The project's own instruction files for the agents: ``workspace.instructions``.

A project often tells coding agents how to work in it: ``AGENTS.md`` (the
cross-tool convention) and ``CLAUDE.md``, with ``AGENTS.local.md`` and
``CLAUDE.local.md`` as a person's local additions. This daemon is the only
component that reads the user's files, so it reads them here and the backend
puts them in the agents' prompts as the project owner's guidance: context for
the model, never evidence, and never above La Fabrique's own rules
(``backend/app/services/loop/worker/project_instructions.py``).

What is read, after DeepSeek Harness's ``packages/context/agent-instructions``
(MIT; the design, no code taken):

- **The chain.** In each folder from the project root down to each folder the
  request names (``paths``: files or folders the task works in, relative to
  the root; none: the root alone), the base names ``AGENTS.md`` then
  ``CLAUDE.md``, then the local overlays ``AGENTS.local.md`` and
  ``CLAUDE.local.md``. Broad to specific: a folder before the folders inside it.
  The root is the request's ``workspace_root``; nothing above it is read, and
  no file from the person's home (DeepSeek Harness's user-global chain) either.
- **Duplicates.** In one folder, a file whose content, trimmed, matches an
  earlier one is reported as ``duplicate`` of it and not sent again (a
  ``CLAUDE.md`` that repeats its ``AGENTS.md``).
- **The budget.** ``max_bytes`` (UTF-8, default ``DEFAULT_MAX_BYTES``, at most
  ``MAX_BYTES``) bounds the text sent. The most specific files are kept first:
  a broader file that does not fit is left out whole (``budget``), and only
  the most specific one is cut, at a character boundary (``truncated``).
  A file over ``MAX_SOURCE_BYTES`` is not read (``too_large``).
- **Guards.** A folder a listing skips (dependencies, build output, VCS data)
  or that may hold secrets is not entered; a file that resolves outside the
  project (a symlink out), that is not a regular file, or whose name may hold
  secrets is never read. A path with ``..`` or an absolute one is ignored and
  named in ``ignored``.

Each file sent carries the sha256 of the bytes this daemon read (the whole
file, also when its text was cut): an observation of what was on disk, which
the backend records beside the prompt. Announced as a subject (§2.1): the
backend asks only a daemon that announces it, or one that announces nothing,
and an older daemon that does not answer leaves the prompt as it was.
"""

from __future__ import annotations

import hashlib
from pathlib import Path, PurePosixPath
from typing import Any, Dict, List, Optional, Tuple

import workspace_read

SUBJECT = "workspace.instructions"
BASE_NAMES = ("AGENTS.md", "CLAUDE.md")
LOCAL_NAMES = ("AGENTS.local.md", "CLAUDE.local.md")
DEFAULT_MAX_BYTES = 12 * 1024
MAX_BYTES = 64 * 1024
MAX_SOURCE_BYTES = 256 * 1024
MAX_PATHS = 50
MAX_FOLDERS = 64
TRUNCATED_NOTE = "\n[… cut here to fit the instruction budget]"


def _budget(value: Any) -> int:
    try:
        budget = int(value) if value is not None else DEFAULT_MAX_BYTES
    except (TypeError, ValueError):
        budget = DEFAULT_MAX_BYTES
    return max(0, min(budget, MAX_BYTES))


def _clean(path: Any) -> Optional[str]:
    """*path* as a posix path relative to the root, or ``None`` when it may not be one."""
    if not isinstance(path, str):
        return None
    text = path.strip().replace("\\", "/")
    pure = PurePosixPath(text)
    if not text or pure.is_absolute() or ".." in pure.parts or ":" in text:
        return None
    return "/".join(part for part in pure.parts if part not in ("", "."))


def _folder_chain(root: Path, relative: str, resolve) -> List[str]:
    """The folders from the root down to the folder of *relative* (or itself),
    stopping before one that does not exist, leaves the project or is skipped."""
    chain = [""]
    parts = [p for p in relative.split("/") if p]
    for depth in range(1, len(parts) + 1):
        folder = "/".join(parts[:depth])
        name = parts[depth - 1]
        if name in workspace_read.SKIP_DIRS or name in workspace_read.SENSITIVE_DIRS:
            break
        target = resolve(str(root), folder)
        inside = workspace_read._inside(root, target) if target is not None else None
        if inside is None or not inside.is_dir():
            break
        chain.append(folder)
    return chain


def folders(root: Path, paths: List[str], resolve) -> List[str]:
    """Every folder whose instruction files apply, broad to specific."""
    found = {""}
    for relative in paths:
        found.update(_folder_chain(root, relative, resolve))
    ordered = sorted(found, key=lambda f: (0 if not f else f.count("/") + 1, f))
    return ordered[:MAX_FOLDERS]


def _read(root: Path, relative: str, resolve) -> Tuple[Optional[bytes], str]:
    """The file's bytes, or ``None`` and why it was not read (``""``: absent)."""
    target = resolve(str(root), relative)
    if target is None:
        return None, "outside"
    lexical = root / relative
    if not lexical.exists() and not lexical.is_symlink():
        return None, ""
    inside = workspace_read._inside(root, target)
    if inside is None:
        return None, "outside"
    if workspace_read.is_sensitive(root, inside):
        return None, "sensitive"
    if not inside.is_file():
        return None, "not_a_file"
    try:
        if inside.stat().st_size > MAX_SOURCE_BYTES:
            return None, "too_large"
        with inside.open("rb") as handle:
            raw = handle.read(MAX_SOURCE_BYTES + 1)
    except OSError:
        return None, "unreadable"
    if len(raw) > MAX_SOURCE_BYTES:
        return None, "too_large"
    return raw, "read"


def _cut(text: str, budget: int) -> str:
    """*text* within *budget* UTF-8 bytes with the note, never splitting a character."""
    room = budget - len(TRUNCATED_NOTE.encode("utf-8"))
    if room <= 0:
        return ""
    head = text.encode("utf-8")[:room].decode("utf-8", errors="ignore")
    return head.rstrip() + TRUNCATED_NOTE


def _candidates(root: Path, chain: List[str], resolve) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """The files read, broad to specific, and those not sent with their reason."""
    read: List[Dict[str, Any]] = []
    skipped: List[Dict[str, Any]] = []
    for folder in chain:
        seen: Dict[str, str] = {}
        for name in BASE_NAMES + LOCAL_NAMES:
            relative = f"{folder}/{name}" if folder else name
            raw, outcome = _read(root, relative, resolve)
            if raw is None:
                if outcome:
                    skipped.append({"path": relative, "reason": outcome})
                continue
            text = raw.decode("utf-8", errors="replace")
            key = text.strip()
            digest = hashlib.sha256(raw).hexdigest()
            if not key:
                skipped.append({"path": relative, "reason": "empty", "sha256": digest})
                continue
            if key in seen:
                skipped.append({"path": relative, "reason": "duplicate", "duplicate_of": seen[key], "sha256": digest})
                continue
            seen[key] = relative
            read.append({"path": relative, "folder": folder, "sha256": digest, "bytes": len(raw), "text": text})
    return read, skipped


def collect(workspace_path: str, data: Dict[str, Any], resolve) -> Dict[str, Any]:
    """The reply to ``workspace.instructions`` for the project in *workspace_path*."""
    root = workspace_read._root(workspace_path)
    budget = _budget(data.get("max_bytes"))
    raw_paths = data.get("paths") or []
    if not isinstance(raw_paths, list):
        raise workspace_read.ReadError(400, "paths must be a list of paths relative to the project.")
    if len(raw_paths) > MAX_PATHS:
        raise workspace_read.ReadError(400, f"At most {MAX_PATHS} paths may be asked at once.")
    cleaned = [(p, _clean(p)) for p in raw_paths]
    ignored = sorted({str(p)[:200] for p, c in cleaned if c is None})
    chain = folders(root, [c for _, c in cleaned if c], resolve)
    read, skipped = _candidates(root, chain, resolve) if budget > 0 else ([], [])
    # The most specific first: a broader file that does not fit is left out
    # whole; only the most specific one is cut to fit.
    kept: Dict[int, Dict[str, Any]] = {}
    used = 0
    for index in range(len(read) - 1, -1, -1):
        entry = read[index]
        size = len(entry["text"].encode("utf-8"))
        if used + size <= budget:
            kept[index] = {**entry, "truncated": False}
            used += size
        elif not kept:
            text = _cut(entry["text"], budget)
            if text:
                kept[index] = {**entry, "text": text, "truncated": True}
                used += len(text.encode("utf-8"))
            else:
                skipped.append({"path": entry["path"], "reason": "budget", "sha256": entry["sha256"]})
        else:
            skipped.append({"path": entry["path"], "reason": "budget", "sha256": entry["sha256"]})
    files = [kept[i] for i in sorted(kept)]
    return {
        "files": files,
        "skipped": sorted(skipped, key=lambda s: s["path"]),
        "folders": chain,
        "ignored": ignored,
        "max_bytes": budget,
        "bytes": used,
        "names": list(BASE_NAMES + LOCAL_NAMES),
    }


async def handle_instructions(nc, msg, reply, request_body, resolve) -> None:
    """``workspace.instructions`` → the project's instruction files, broad to specific."""
    await workspace_read._serve(nc, msg, reply, request_body, resolve, collect)


# (subject, handler) for the daemon's subscription loop.
HANDLERS = ((SUBJECT, handle_instructions),)
