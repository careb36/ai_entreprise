"""Which files are dependency lock files, and how each is regenerated (issue #1014).

Pure functions and data; ``lock_regen`` runs the package manager. A lock file
is a resolver's output, so two branches' versions are never merged as text and
never given to a model: the project's own package manager writes it again from
the merged manifest.

``TOOLS`` holds the package managers the daemon regenerates a lock file with.
Each starts from the lock file already there and keeps the versions it holds
(documentation read 2026-12-22):

- npm (docs.npmjs.com, CLI 11.21.3): ``--package-lock-only`` updates only
  ``package-lock.json``, without ``node_modules``; ``--ignore-scripts`` runs no
  package script.
- Poetry (python-poetry.org, 2.5): ``poetry lock`` does not update packages
  already in the lock file (``--regenerate`` would). In Poetry 1 the same is
  ``poetry lock --no-update``.
- uv (docs.astral.sh, reference of 0.14.0): ``uv lock`` uses the lock file's
  contents as preferences (``--upgrade`` would not); ``--no-build`` builds no
  third-party source distribution.

Every other name in ``NAMES`` is a lock file no tool here regenerates: its
conflict is a person's. ``go.sum`` is not one: it lists checksums, not a
resolution, and its lines may be joined.
"""

from __future__ import annotations

import json
import re
import shlex
from pathlib import PurePosixPath
from typing import Any, Callable, Dict, List, NamedTuple, Optional

import manifest_deps

# Kept equal to the backend's ``services/contracts/lock_files.NAMES`` by a test.
NAMES = frozenset({
    "package-lock.json", "npm-shrinkwrap.json", "yarn.lock", "pnpm-lock.yaml", "bun.lock", "bun.lockb",
    "poetry.lock", "uv.lock", "pdm.lock", "pylock.toml", "pipfile.lock",
    "cargo.lock", "composer.lock", "gemfile.lock", "packages.lock.json", "gradle.lockfile", "mix.lock",
    "pubspec.lock", "podfile.lock", "package.resolved", "flake.lock",
})
_MARKER = re.compile(r"^(<{7}|={7}|>{7}|\|{7})( |\r?$)", re.MULTILINE)
_VERSION = re.compile(r"\d+(?:\.\d+)+")


class Tool(NamedTuple):
    name: str
    manifest: str
    command: Callable[[str], str]  # The tool's version -> the command.


def _npm(_version: str) -> str:
    return "npm install --package-lock-only --ignore-scripts --no-audit --no-fund"


def _poetry(version: str) -> str:
    keep = " --no-update" if version.startswith("1.") else ""
    # No virtualenv: with ``virtualenvs.in-project`` it would be made in the project.
    return f"POETRY_VIRTUALENVS_CREATE=false poetry lock{keep} --no-interaction"


def _uv(_version: str) -> str:
    return "uv lock --no-build --no-python-downloads --no-progress"


TOOLS: Dict[str, Tool] = {
    "package-lock.json": Tool("npm", "package.json", _npm),
    "poetry.lock": Tool("poetry", "pyproject.toml", _poetry),
    "uv.lock": Tool("uv", "pyproject.toml", _uv),
}


def is_lock_file(path: str) -> bool:
    return PurePosixPath(path).name.lower() in NAMES


def tool_for(path: str) -> Optional[Tool]:
    return TOOLS.get(PurePosixPath(path).name)


def manifest_of(path: str) -> str:
    """The manifest beside the lock file *path* (one ``tool_for`` knows)."""
    return str(PurePosixPath(path).with_name(TOOLS[PurePosixPath(path).name].manifest))


def in_folder(path: str, command: str) -> str:
    """*command*, run in the folder of *path*."""
    folder = str(PurePosixPath(path).parent)
    return command if folder == "." else f"cd {shlex.quote('./' + folder)} && {command}"


def version_in(output: str) -> str:
    """The version a tool's ``--version`` printed, or ``""``."""
    found = _VERSION.search(output)
    return found.group(0) if found else ""


def _plain(name: Any) -> str:
    """A Python distribution's normalized name (PEP 503)."""
    return re.sub(r"[-_.]+", "-", str(name)).lower()


def _missing_npm(manifest: bytes, lock: Any) -> List[str]:
    declared = json.loads(manifest)
    packages = lock.get("packages")
    if isinstance(packages, dict):  # lockfileVersion 2 and 3: the root's own entry repeats the manifest.
        root = packages.get("") or {}
        groups = ("dependencies", "devDependencies", "optionalDependencies")
        have = {name: spec for group in groups for name, spec in (root.get(group) or {}).items()}
        return sorted({name for group in groups for name, spec in (declared.get(group) or {}).items()
                       if have.get(name) != spec})
    have = lock.get("dependencies") or {}
    return sorted({row["name"] for row in manifest_deps._package_json(manifest)
                   if row["group"] != "peer" and row["name"] not in have})


def _missing_python(manifest: bytes, lock: Any) -> List[str]:
    own = _plain(((manifest_deps._toml.loads(manifest.decode("utf-8")).get("project")) or {}).get("name") or "")
    have = {_plain(p.get("name")) for p in lock.get("package") or [] if isinstance(p, dict)}
    named = {_plain(row["name"]) for row in manifest_deps._pyproject(manifest)}
    return sorted(named - have - {own})  # An extra may name the project itself.


def problem(path: str, manifest: bytes, lock: bytes) -> Optional[str]:
    """Why *lock* is not a lock file of *manifest*, or ``None``.

    It must parse, hold no conflict marker and name every dependency the
    merged manifest declares, which includes each one either side added."""
    try:
        text = lock.decode("utf-8")
        if _MARKER.search(text):
            return "conflict markers are left in it"
        if path.endswith(".json"):
            missing = _missing_npm(manifest, json.loads(text))
        elif manifest_deps._toml is None:
            return "it could not be checked: this daemon's Python has no TOML reader (3.11 or later has one)"
        else:
            missing = _missing_python(manifest, manifest_deps._toml.loads(text))
    except (ValueError, TypeError, AttributeError, RecursionError) as exc:
        return f"it or its manifest does not parse ({type(exc).__name__})"
    if missing:
        return f"it does not hold what the merged manifest declares: {', '.join(missing[:20])}"
    return None
