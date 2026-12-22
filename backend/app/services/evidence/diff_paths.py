"""The paths a run changes, from every source that names one.

``changed_paths`` lists them for the required checks and the policy: what the
producer declared, the files its answer delivered, what the daemon reported,
and the paths its artifact's diff names. ``from_artifact`` reads the last: a
producer that sends a diff and declares no file still says, in the diff, what
it changes. Like any declared path, one read here may add to a classification
or a requirement, never remove one.

Once the platform has the daemon's report, what changed is what the disk
shows, and a diff quoted in a document or an answer names nothing.
"""

from __future__ import annotations

import re
from itertools import pairwise
from typing import Any

from models.agent_run import AgentRun

from services.evidence.evidence_origin import is_platform
from services.evidence.review_changes import parse_unified_diff

_QUOTED = r'"(?:[^"\\]|\\.)*"'
_QUOTED_HEADER = re.compile(rf"^diff --git ({_QUOTED}|\S+) ({_QUOTED}|\S+)\s*$")
_MOVED = re.compile(r"^(?:rename|copy) (?:from|to) (.+)$")
_ESCAPE = re.compile(r"\\([0-7]{1,3}|.)", re.DOTALL)
_ESCAPED = {"n": b"\n", "t": b"\t", "r": b"\r"}
# git's prefixes: a/ b/, and with ``diff.mnemonicPrefix`` c/ i/ o/ w/.
_PREFIX = re.compile(r"^[abciow]/")


def _unquoted(name: str) -> str:
    """git's C-style quoting (``core.quotePath``) read back."""
    if not (len(name) > 1 and name.startswith('"') and name.endswith('"')):
        return name
    out, last = b"", 0
    inner = name[1:-1]
    for match in _ESCAPE.finditer(inner):
        out += inner[last : match.start()].encode()
        code = match[1]
        out += (
            bytes([int(code, 8) & 0xFF])
            if code[0] in "01234567"
            else _ESCAPED.get(code, code.encode())
        )
        last = match.end()
    out += inner[last:].encode()
    return out.decode("utf-8", errors="replace")


def _name(raw: str, prefixed: bool = True) -> str | None:
    """A path as a diff header names it: no timestamp, quotes or prefix."""
    name = _unquoted(raw.split("\t", 1)[0].strip())
    if not name or name == "/dev/null":
        return None
    return _PREFIX.sub("", name, count=1) if prefixed else name


def paths_in(text: str | None) -> list[str]:
    """Every path the diffs in *text* name, both sides of a rename included."""
    if not text:
        return []
    found: list[str | None] = []
    for entry in parse_unified_diff(text):
        found += [_name(entry["path"], False), _name(entry["old_path"] or "", False)]
    lines = text.split("\n")
    for line in lines:
        if line.startswith("diff --git ") and (header := _QUOTED_HEADER.match(line)):
            found += [_name(header[1]), _name(header[2])]
        elif moved := _MOVED.match(line):
            found.append(_name(moved[1], False))
    for before, after in pairwise(lines):
        if before.startswith("--- ") and after.startswith("+++ "):
            found += [_name(before[4:]), _name(after[4:])]
    return list(dict.fromkeys(path for path in found if path))


def from_artifact(
    run: AgentRun, evidence: dict[str, Any] | None, origin: dict[str, Any]
) -> list[str]:
    """The paths the run's artifact changes by its diff; none when the
    platform's daemon reported what was written."""
    if is_platform(origin) and isinstance(
        (evidence or {}).get("workspace_writes"), list
    ):
        return []
    return paths_in(run.artifact_text)


def changed_paths(
    run: AgentRun,
    evidence: dict[str, Any] | None,
    delivered: list[dict[str, Any]],
    diffed: list[str],
) -> list[str]:
    """Every path the delivery changes: declared, delivered, reported written
    or named by the artifact's diff."""
    paths: list[Any] = [
        p for p in (run.claims or {}).get("files") or [] if isinstance(p, str)
    ]
    paths += [f.get("path") for f in delivered if isinstance(f, dict)]
    writes = (evidence or {}).get("workspace_writes")
    if isinstance(writes, list):
        paths += [w.get("path") for w in writes if isinstance(w, dict)]
    return [p for p in [*paths, *diffed] if isinstance(p, str) and p]
