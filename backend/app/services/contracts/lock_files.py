"""Dependency lock files in a merge conflict, as pure functions (issue #1014).

A lock file is a resolver's output: two branches' versions are never merged as
text and never given to a model. The workspace daemon regenerates it with the
project's package manager, in the sandbox, once the merge's other files are
resolved (``vscode-daemon/lock_regen.py``, PROTOCOL.md §5.21), or a person
resolves the conflict with the reason in view.

``NAMES`` is kept equal to the daemon's: a daemon from before this sends a
lock file's regions like any other file's, and the backend must know not to
ask an agent for them. What the daemon says of each lock file (``path``,
``state``, ``reason`` and ``observed``) is kept as it came: observations, in a
field of their own, never beside an agent's ``claim``.
"""

from __future__ import annotations

from typing import Any

NAMES = frozenset(
    {
        "package-lock.json",
        "npm-shrinkwrap.json",
        "yarn.lock",
        "pnpm-lock.yaml",
        "bun.lock",
        "bun.lockb",
        "poetry.lock",
        "uv.lock",
        "pdm.lock",
        "pylock.toml",
        "pipfile.lock",
        "cargo.lock",
        "composer.lock",
        "gemfile.lock",
        "packages.lock.json",
        "gradle.lockfile",
        "mix.lock",
        "pubspec.lock",
        "podfile.lock",
        "package.resolved",
        "flake.lock",
    }
)
METHOD = "lock-regenerated"
WAITING = "waiting"
PERSON = "person"
REASON_MAX_CHARS = 600


def is_lock_file(path: Any) -> bool:
    return isinstance(path, str) and path.rsplit("/", 1)[-1].lower() in NAMES


def notes_of(holder: Any) -> list[dict[str, Any]]:
    """The daemon's entry per lock file of a conflict, an update or a report."""
    listed = holder.get("lock_files") if isinstance(holder, dict) else None
    return [n for n in listed or [] if isinstance(n, dict) and n.get("path")]


def waits(conflict: Any) -> bool:
    """Whether the daemon regenerates a lock file once this conflict's other
    files are resolved: the resolution then takes as long as that may."""
    return any(n.get("state") == WAITING for n in notes_of(conflict))


def reason(holder: Any) -> str | None:
    """Why the lock files of *holder* are left to a person, or ``None``."""
    said = [
        f"{n['path']}: {n.get('reason') or 'not regenerated'}"
        for n in notes_of(holder)
        if n.get("state") == PERSON
    ]
    return "; ".join(said)[:REASON_MAX_CHARS] or None


def resolved_files(files: Any) -> list[dict[str, Any]]:
    """The files a merge was resolved in by rule: the path, the method and, for
    a regenerated lock file, what the daemon observed of the run."""
    return [
        {"path": f.get("path"), "method": f.get("method")}
        | ({"observed": f["observed"]} if isinstance(f.get("observed"), dict) else {})
        for f in files or []
        if isinstance(f, dict)
    ]


def of_integration(details: Any) -> list[dict[str, Any]]:
    """Every lock file an integration met, regenerated or not, for the page."""
    details = details if isinstance(details, dict) else {}
    seen = [
        {
            "branch": merge.get("branch"),
            "path": f.get("path"),
            "state": "regenerated",
            "reason": None,
            "observed": f.get("observed"),
        }
        for merge in details.get("resolved") or []
        for f in merge.get("files") or []
        if f.get("method") == METHOD
    ]
    return seen + [
        {"branch": conflict.get("branch"), "observed": None} | note
        for conflict in details.get("conflicts") or []
        for note in notes_of(conflict)
    ]


__all__ = [
    "METHOD",
    "NAMES",
    "PERSON",
    "WAITING",
    "is_lock_file",
    "notes_of",
    "of_integration",
    "reason",
    "resolved_files",
    "waits",
]
