"""A person edits a held conflict resolution before accepting it (issue #781).

``resolution_accept`` lets a Manager accept DevOps's held proposal as it was
written. Often the proposal is nearly right: one region keeps a line it
should not, or a drop DevOps named is better kept. Rather than resolve the
whole merge by hand, the person amends DevOps's region texts on the sprint
page and accepts the result.

- **The edit is the person's claim.** It is kept on the note's ``accepted``
  entry as ``edit`` (who, the region texts and the lines the person names as
  dropped, with a reason), apart from DevOps's ``claim`` and from the daemon's
  ``observed`` report. Its hash is computed here, by the platform, over what
  the backend sends; the browser's word is never the record.
- **Only DevOps's regions change.** The edit names the same files as the
  held proposal and, per file, as many regions: no file git merged on its
  own, no new file. Its texts are kept whole (at most ``CLAIM_MAX_CHARS``
  together), so what was committed is what the page shows.
- **The platform verifies it again, all or nothing.** The daemon
  (``workspace.git.resolve`` with ``accept.edited``) starts the merge again
  and runs every check DevOps's proposal ran: no marker, each file parses,
  the rest of each file is git's merge, no test lost, and every line either
  side added is still there or named by the person. It commits only when the
  lines it drops are exactly those the person named; an edit that keeps both
  sides names none. Otherwise nothing is written and the note keeps what the
  daemon observed (the lines lost per side), so the person can name them and
  try again.
- **Then the merged tree.** After a commit the route integrates the sprint
  again, as after an acceptance: the suite, the type check and the lint
  (both compared with the base) judge it, and a failure holds the sprint
  for a person (``tests_failed``, ``checks_failed``); it is not published,
  approved or merged locally on its own.
- **Who.** Editing is accepting: the same route, the same Manager role and
  the same segregation of duties (``sod.ACCEPT_HELD``). The audit entry names
  the person as both editor and acceptor, with the edit's hash.

Reference (design only, no code): GitHub's suggested changes in a pull
request review (a person amends a proposed change, the result is committed
under their name and the checks run again on it), Copilot coding agent's
review loop (a person's edit to the agent's branch is re-checked by CI before
it can merge), and OpenHands' and Devin's review-then-apply flow (the person
edits the agent's diff in the editor, the platform re-runs the tests).
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from services.contracts.conflict_prompt import CLAIM_MAX_CHARS

# The daemon's limits on named drops (``git_resolve_checks``).
MAX_DROPS = 200
MAX_DROP_LINE = 2_000
MAX_DROP_REASON = 500
SIDES = ("ours", "theirs")


class EditRefused(ValueError):
    """The edit does not fit the held proposal; nothing is sent to the daemon."""


def _region_counts(note: dict[str, Any]) -> dict[str, int]:
    claim = note.get("claim") or {}
    return {
        entry.get("path"): len(entry.get("regions") or [])
        for entry in claim.get("files") or []
        if isinstance(entry, dict) and isinstance(entry.get("path"), str)
    }


def _drops(drops: list[dict[str, Any]], paths: set[str]) -> dict[str, list[dict]]:
    if len(drops) > MAX_DROPS:
        raise EditRefused(f"At most {MAX_DROPS} dropped lines may be named")
    out: dict[str, list[dict[str, str]]] = {}
    for drop in drops:
        path, side = drop.get("path"), drop.get("side")
        line, reason = drop.get("line"), drop.get("reason")
        if path not in paths:
            raise EditRefused(
                f"A dropped line names a file the proposal does not: {path!r}"
            )
        if side not in SIDES:
            raise EditRefused("A dropped line's side is ours or theirs")
        if (
            not isinstance(line, str)
            or not line.strip()
            or "\n" in line
            or len(line) > MAX_DROP_LINE
        ):
            raise EditRefused("A dropped line is one non-empty line")
        if (
            not isinstance(reason, str)
            or not reason.strip()
            or len(reason) > MAX_DROP_REASON
        ):
            raise EditRefused("Each dropped line needs a reason")
        out.setdefault(path, []).append(
            {"side": side, "line": line, "reason": reason.strip()}
        )
    return out


def edited_files(
    note: dict[str, Any], files: list[dict[str, Any]], drops: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """The person's edit as ``workspace.git.resolve`` files; ``EditRefused`` when it does not fit.

    Every file of the held proposal, each with as many regions, no other."""
    counts = _region_counts(note)
    seen: dict[str, list[str]] = {}
    for entry in files:
        path, regions = entry.get("path"), entry.get("regions")
        if path not in counts or path in seen:
            raise EditRefused(
                f"The edit names a file the proposal does not, or twice: {path!r}"
            )
        if (
            not isinstance(regions, list)
            or len(regions) != counts[path]
            or any(not isinstance(t, str) for t in regions)
        ):
            raise EditRefused(
                f"{path}: the edit has {counts[path]} region(s), as the proposal"
            )
        seen[path] = regions
    if set(seen) != set(counts):
        missing = ", ".join(sorted(set(counts) - set(seen)))
        raise EditRefused(f"The edit leaves files of the proposal out: {missing}")
    if sum(len(t) for regions in seen.values() for t in regions) > CLAIM_MAX_CHARS:
        raise EditRefused(f"The edit is longer than {CLAIM_MAX_CHARS} characters")
    named = _drops(drops, set(seen))
    return [
        {
            "path": path,
            "regions": regions,
            **({"drops": named[path]} if path in named else {}),
        }
        for path, regions in seen.items()
    ]


def dropped_of(files: list[dict[str, Any]]) -> dict[str, list[dict[str, str]]]:
    """Per file, the lines the person names as dropped: what the person accepts."""
    return {
        entry["path"]: [
            {"side": d["side"], "line": d["line"]} for d in entry.get("drops") or []
        ]
        for entry in files
    }


def sha256(files: list[dict[str, Any]]) -> str:
    """The platform's hash of the edit it sends: canonical JSON, keys sorted."""
    text = json.dumps(files, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()


def record_of(files: list[dict[str, Any]], by: str) -> dict[str, Any]:
    """The edit as the note keeps it: the person's claim, whole, and its hash."""
    return {
        "by": by,
        "files": [{"path": e["path"], "regions": e["regions"]} for e in files],
        "drops": [
            {"path": e["path"], **drop} for e in files for drop in e.get("drops") or []
        ],
        "sha256": sha256(files),
    }


__all__ = [
    "EditRefused",
    "dropped_of",
    "edited_files",
    "record_of",
    "sha256",
]
