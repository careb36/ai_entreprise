"""Recorded resolutions replayed with ``git rerere``, as a claim the platform checks (issue #781, point 2).

``git rerere`` ("reuse recorded resolution") keeps, under the repository's
common git directory (``rr-cache``, shared by every worktree), the text a
conflict hunk was resolved to, keyed by the hunk itself (both sides sorted, so
the same conflict met the other way round matches). The daemon uses it in two
places, and nowhere else:

- **Record**: when it commits a merge whose conflicts passed its checks (a
  deterministic resolution, ``git_auto_resolve``, or DevOps's verified one,
  ``git_resolve``), the resolution is recorded (``preimage`` when the merge
  stops, ``record`` once the resolved files are staged).
- **Replay**: when a merge stops at a conflict, ``replay`` asks git for the
  recorded resolutions and returns the text of each conflicted file it
  resolved whole. That text is a *candidate*, never trusted by itself: a
  recorded resolution may come from anyone who can write in the git
  directory (the person's own ``git rerere``, an older resolution of a branch
  since changed), so ``git_auto_resolve`` commits it only when it passes every
  check a DevOps resolution passes (no marker, it parses, both sides' added
  lines kept, the text outside the regions is git's merge, no test lost) and
  it writes no line of its own (``own_lines``): every line comes from the
  base, ours or theirs. A replay with a line of its own goes to DevOps as
  before.

Every merge La Fabrique starts runs with ``rerere.enabled=false``
(``git_workspace.merge_one``, ``git_resolve``), so a person's own rerere
setting (``rerere.autoUpdate`` stages a replay) never slips an unchecked
replay into a commit; rerere runs only here, explicitly, with
``rerere.autoUpdate=false``. The repository's configuration is never changed.

No other merge tool is used. Mergiraf, a structured (AST) merge, is
GPL-3.0, which is not on the owner's licence allowlist
(``SECURITY.md``, Licence allowlist) and has no exception in
``.github/licence-exceptions.txt``; it is neither vendored, linked nor
invoked (decision recorded in ``docs/design/merge-conflict-resolution.md``).
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, List, Optional

from git_workspace import run_git

# rerere for this call only: the repository's own configuration is not read for it, nor changed.
_RERERE = ["-c", "rerere.enabled=true", "-c", "rerere.autoUpdate=false", "rerere"]
# A marker line git writes (as ``git_resolve._MARKER``); a file with none is not, or no longer, in conflict.
_MARKER = re.compile(r"^(<{7}|={7}|>{7}|\|{7})( |\r?$)", re.MULTILINE)


def _text(worktree: Path, path: str) -> Optional[str]:
    try:
        return (worktree / path).read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def _marked(text: Optional[str]) -> bool:
    return text is not None and bool(_MARKER.search(text))


def preimage(worktree: Path) -> None:
    """Record the stopped merge's conflicts, so their resolution can be recorded at commit."""
    run_git(_RERERE, worktree, check=False)


def replay(worktree: Path, conflicted: List[str]) -> Dict[str, str]:
    """The text ``git rerere`` gives each of *conflicted* it resolves whole.

    Records the conflicts too (``preimage``). Only a file that had conflict
    markers before and has none after counts: a modify/delete or binary
    conflict has no markers to begin with and is never read as replayed.
    """
    before = {path: _marked(_text(worktree, path)) for path in conflicted}
    preimage(worktree)
    replayed: Dict[str, str] = {}
    for path in conflicted:
        text = _text(worktree, path)
        if before[path] and text is not None and not _marked(text):
            replayed[path] = text
    return replayed


def record(worktree: Path) -> None:
    """Record the resolution of the files just staged, before the merge is committed."""
    run_git(_RERERE, worktree, check=False)


def own_lines(base: Optional[str], ours: Optional[str], theirs: Optional[str], resolved: str) -> List[str]:
    """The non-blank lines of *resolved* found in none of base, ours and theirs."""
    known = {line.rstrip("\r") for side in (base, ours, theirs) for line in (side or "").splitlines()}
    return [line for line in resolved.splitlines() if line.strip() and line.rstrip("\r") not in known]
