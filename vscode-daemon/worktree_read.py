"""Files as the working tree holds them now, as bytes (issue #700, review of #790).

``workspace.git.read_at`` with ``worktree: true`` answers from the folder at
``workspace_root`` (a task's worktree, or the project) instead of a commit.
The backend asks right before it runs a company's ``command`` standard: the
delivery's tests run first and mount that folder writable, so a guard script
may differ from the commit, and the command runs what is on disk. The backend
hashes the bytes it receives and runs the command only when every guard is
the activated one (``docs/archive/design/COMPANY_STANDARDS.md`` §10 T3).

Same shape and statuses as a commit read (``git_read_at``): per path
``present`` with ``content_b64``, or ``missing``, ``symlink`` (refused: a
link anywhere along the path, since its target is not the file reviewed),
``not_file`` or ``too_large``; ``folders`` lists every file under each
folder, recursively and sorted, never following a link. The reply carries
``"worktree": true``, so a daemon that predates the flag (and would read the
default branch instead) is told apart and its answer refused. Bytes only,
never a hash (rule 6 of ``docs/POSITIONING.md``).
"""

from __future__ import annotations

import base64
import os
import stat
from pathlib import Path
from typing import Any, Dict, List, Optional

MAX_FILE_BYTES = 1024 * 1024
MAX_TOTAL_BYTES = 16 * 1024 * 1024
MAX_FOLDER_FILES = 5000


class _Reader:
    def __init__(self, root: Path):
        self.root, self.left = root, MAX_TOTAL_BYTES

    def _walk_status(self, relative: str) -> Optional[str]:
        """``symlink`` when a component of *relative* is a link, ``missing``
        when one is absent, else None."""
        current = self.root
        for part in relative.split("/"):
            current = current / part
            try:
                mode = os.lstat(current).st_mode
            except FileNotFoundError:
                return "missing"
            except OSError:
                return "not_file"
            if stat.S_ISLNK(mode):
                return "symlink"
        return None

    def entry(self, relative: str) -> Dict[str, Any]:
        problem = self._walk_status(relative)
        if problem:
            return {"path": relative, "status": problem}
        full = self.root / relative
        if not full.is_file():
            return {"path": relative, "status": "not_file"}
        size = full.stat().st_size
        if size > MAX_FILE_BYTES or size > self.left:
            return {"path": relative, "status": "too_large"}
        data = full.read_bytes()
        self.left -= len(data)
        return {"path": relative, "status": "present",
                "content_b64": base64.b64encode(data).decode("ascii")}

    def folder(self, relative: str) -> Dict[str, Any]:
        problem = self._walk_status(relative)
        if problem == "missing":
            return {"path": relative, "status": "missing", "files": []}
        if problem:
            return {"path": relative, "status": "present", "files": [{"path": relative, "status": problem}]}
        full = self.root / relative
        if full.is_file():
            return {"path": relative, "status": "present", "files": [self.entry(relative)]}
        names: List[str] = []
        for dirpath, dirnames, filenames in os.walk(full, followlinks=False):
            base = Path(dirpath).relative_to(self.root).as_posix()
            # A linked folder is listed as a link, never entered.
            names += [f"{base}/{d}" for d in dirnames if os.path.islink(os.path.join(dirpath, d))]
            names += [f"{base}/{f}" for f in filenames]
            if len(names) > MAX_FOLDER_FILES:
                return {"path": relative, "status": "present", "files": [{"path": relative, "status": "too_large"}]}
        files = [self.entry(n) for n in sorted(names)]
        return {"path": relative, "status": "present" if files else "missing", "files": files}


def read_worktree(root: Path, paths: List[str], folders: List[str]) -> Dict[str, Any]:
    """The answer to ``workspace.git.read_at`` with ``worktree: true``; *paths*
    and *folders* already checked to stay inside the repository."""
    reader = _Reader(root)
    return {
        "ok": True, "worktree": True, "commit": None, "base": None,
        "files": [reader.entry(p) for p in paths],
        "folders": [reader.folder(f) for f in folders],
        "sandbox_required": os.getenv("FABRIQUE_SANDBOX_REQUIRED", "").strip().lower(),
    }
