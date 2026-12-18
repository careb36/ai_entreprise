"""Whole files published in one step, and the daemon's private state.

Ported from DeepSeek Harness (``packages/util/atomic-write/src/index.ts``,
``writeFileAtomic`` and ``renameAtomicTemp``; MIT, Copyright (c) 2026
DeepSeek), and its defensive pattern for temporary and state files
(``docs/defensive-patterns/general.md``: a private ``0700`` folder, random
names, exclusive owner-only opens):

- ``replace(target, data)``: *data* is written to a sibling opened with an
  exclusive create (``O_EXCL``, and ``O_NOFOLLOW`` where the system has it),
  so a symlink planted at the temporary path is refused, never followed; the
  existing file's mode is carried onto it, and it is renamed over *target*,
  so a reader sees the old bytes or the new ones, never half a file. A new
  file gets the default mode (``0666`` less the umask, applied by the
  system, so no thread changes the process umask).
- On Windows, an editor or an antivirus holding the file makes the rename
  fail for a moment (``EACCES``, ``EBUSY``, ``EPERM``): it is tried again up
  to ``RENAME_RETRY_LIMIT`` times, waiting 20 ms then doubling up to 200 ms.
  Any other failure, or the last one, removes the temporary file and is
  raised.
- ``private_dir(path)`` and ``write_private(path, data)``: the daemon's state
  (the original bytes of edited files, delivery snapshots and journal, the
  repository map cache) lives in ``0700`` folders, made so when the daemon
  creates them and tightened when they already exist, in ``0600`` files.
  On Windows the modes are not enforced; the folders inherit the profile's
  ACL, which is the owner's.
"""

from __future__ import annotations

import errno
import os
import secrets
import stat
import sys
import time
from pathlib import Path
from typing import Optional

PRIVATE_DIR_MODE = 0o700
PRIVATE_FILE_MODE = 0o600
DEFAULT_FILE_MODE = 0o666  # Less the umask, as any new file.
RENAME_RETRY_LIMIT = 8
RENAME_RETRY_INITIAL_SECONDS = 0.02
RENAME_RETRY_MAX_SECONDS = 0.2
TRANSIENT_RENAME_ERRORS = frozenset({errno.EACCES, errno.EBUSY, errno.EPERM})
_CREATE_FLAGS = (
    os.O_WRONLY | os.O_CREAT | os.O_EXCL
    | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0) | getattr(os, "O_CLOEXEC", 0)
)


def _windows() -> bool:
    return sys.platform == "win32"


def _transient(exc: OSError) -> bool:
    """Whether Windows reported a passing interference with the rename."""
    return _windows() and exc.errno in TRANSIENT_RENAME_ERRORS


def rename(source: Path, target: Path) -> None:
    """``os.replace``, tried again on a transient Windows failure."""
    delay = RENAME_RETRY_INITIAL_SECONDS
    for attempt in range(RENAME_RETRY_LIMIT + 1):
        try:
            os.replace(source, target)
            return
        except OSError as exc:
            if attempt >= RENAME_RETRY_LIMIT or not _transient(exc):
                raise
        time.sleep(delay)
        delay = min(delay * 2, RENAME_RETRY_MAX_SECONDS)


def _publish(target: Path, data: bytes, mode: int, carry_mode: bool) -> None:
    folder = target.parent
    existing: Optional[os.stat_result] = None
    if carry_mode:
        try:
            existing = os.stat(target)
        except FileNotFoundError:
            existing = None
    temporary = folder / f".{target.name}.{secrets.token_hex(6)}.tmp"
    handle = os.open(temporary, _CREATE_FLAGS, mode)
    try:
        with os.fdopen(handle, "wb") as out:
            out.write(data)
        if existing is not None:
            os.chmod(temporary, stat.S_IMODE(existing.st_mode))
        rename(temporary, target)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def replace(target: Path, data: bytes) -> None:
    """*data* published at *target* in one step, keeping an existing file's mode."""
    _publish(Path(target), data, DEFAULT_FILE_MODE, carry_mode=True)


def private_dir(path: Path) -> Path:
    """*path* as a ``0700`` folder: each folder made here is ``0700``; an
    existing one that is not a symlink is tightened to it."""
    path = Path(path)
    missing = []
    folder = path
    while not os.path.lexists(folder) and folder != folder.parent:
        missing.append(folder)
        folder = folder.parent
    for made in reversed(missing):
        try:
            os.mkdir(made, PRIVATE_DIR_MODE)
        except FileExistsError:
            pass  # Made meanwhile by another thread.
    if not _windows():
        info = os.lstat(path)
        if stat.S_ISDIR(info.st_mode) and stat.S_IMODE(info.st_mode) != PRIVATE_DIR_MODE:
            try:
                os.chmod(path, PRIVATE_DIR_MODE)
            except PermissionError:
                pass  # Not ours to change; what is written in it stays 0600.
    if not path.is_dir():
        raise NotADirectoryError(errno.ENOTDIR, "not a folder", str(path))
    return path


def write_private(path: Path, data: bytes) -> None:
    """*data* published at *path* as a ``0600`` file in a ``0700`` folder."""
    path = Path(path)
    private_dir(path.parent)
    _publish(path, data, PRIVATE_FILE_MODE, carry_mode=False)
