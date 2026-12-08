"""Whole files and folders in the edit session: ``workspace.edit`` with ``op``
``rename`` and ``delete_folder`` (issue #832).

Design: ``docs/design/move-and-delete-files.md`` (A rename, A folder). Until
then a Developer renamed a file by moving every line into a new file and
deleting the emptied original, two calls or more with line numbers to get
right, and could not remove a folder at all.

- ``rename`` moves a whole file. The daemon reads ``path``, writes the same
  bytes to ``to_path`` (with its folders), reads them back, and only then
  removes ``path``: both or neither. ``moved_sha256`` is the daemon's sha256
  of those bytes, never the request's. Both ends follow an edit's rules
  (inside the project, never VCS metadata, no symlink along the way, never a
  file that may hold secrets, a UTF-8 text file of at most ``EDIT_MAX_BYTES``,
  ``EDIT_MAX_FILES`` per session) and the file must still parse under its new
  name. ``to_path`` must not exist: a rename never replaces a file. The shape
  is Codex CLI's ``apply_patch`` ``*** Move to:`` (Apache-2.0: a rename is
  one operation that writes the destination and removes the source) and the
  Language Server Protocol's ``RenameFile`` without ``overwrite``; the refusal
  to write over an existing file is OpenHands' and the Copilot coding agent's
  ``str_replace_editor`` ``create`` rule.
- ``delete_folder`` removes a folder only once nothing is left in it but
  folders and files this session created, still holding what it last wrote.
  A file that existed before the session is deleted on its own first
  (``delete``, only once empty), so every deletion of a project file stays
  one observation with its hash. No symlink is followed or removed. The
  observation names each folder and each file removed, with the sha256 the
  daemon read. LSP's ``DeleteFile`` without ``recursive``, widened only to
  the session's own files.

At ``workspace.edit.finish`` a renamed file comes back as its source
``deleted`` and its target ``created``, delivered by the entries that already
exist. A folder that existed before the session and is still gone is put
back and reported under ``folders``; the delivery removes it with a
``{"path", "delete_folder": true}`` entry, only while it is an empty real
folder (``deliver_delete_folder``), after the delivery's file deletions.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, List

import workspace_edit as edit
import workspace_move as move
import workspace_read
from workspace_read import ReadError

# What one folder deletion may walk: folders and files together.
FOLDER_MAX_ENTRIES = 200
BLOCKERS_SHOWN = 10


def _plain(root: Path, relative: Any, resolve) -> Path:
    """The path *relative* names, refused unless it leads there: inside the
    project, no VCS metadata, no symlink or ``..`` along the way."""
    target = workspace_read._target(root, relative, resolve)
    if target != root.joinpath(*Path(relative).parts):
        raise ReadError(400, f"Not a plain path inside the project (a symlink or `..` along the way): {relative}")
    return target


def _relative(root: Path, path: Path) -> str:
    return path.relative_to(root).as_posix()


def _secret_folder(root: Path, target: Path) -> bool:
    parts = set(target.relative_to(root).parts)
    return workspace_read.is_sensitive(root, target) or bool(parts & workspace_read.SENSITIVE_DIRS)


def rename_file(workspace_path: str, data: Dict[str, Any], resolve) -> Dict[str, Any]:
    """Move the whole file ``path`` to ``to_path``, the same bytes, checked."""
    root = workspace_read._root(workspace_path)
    folder = edit._session_folder(data.get("session"))
    path, to_path = data.get("path"), data.get("to_path")
    if not isinstance(to_path, str) or not to_path.strip():
        raise ReadError(400, "to_path is required: the file's new path.")
    source = _plain(root, path, resolve)
    target = _plain(root, to_path, resolve)
    if not source.is_file():
        raise ReadError(404, f"No such file: {path}")
    if source == target:
        raise ReadError(400, "to_path is the file itself: the rename changes nothing.")
    if workspace_read.is_sensitive(root, target):  # First: never says whether one exists.
        raise ReadError(403, f"A file that may hold secrets is never written: {to_path}")
    if os.path.lexists(target):
        raise ReadError(409, f"{to_path} already exists: a rename never replaces a file. "
                             "Move lines into it with workspace__move, or choose a new path.")
    src_rel, dst_rel = _relative(root, source), _relative(root, target)
    manifest, files = move._session(folder, root)
    move._room(files, [src_rel, dst_rel])
    text = move._text_of(root, source, path)  # Never a secret; text within the bound.
    before = source.read_bytes()
    if before != text.encode("utf-8"):
        raise ReadError(409, f"{path} changed while it was read; read it again. Not applied.")
    move._check_current(files, src_rel, before, path)
    move._check_current(files, dst_rel, None, to_path)  # One it deleted holds nothing yet.
    checker, problem = edit.check_syntax(dst_rel, text)
    if problem:
        raise ReadError(422, f"The rename was not applied, {dst_rel} would not parse ({checker}): {problem}. Nothing changed.")
    dirs = move._new_dirs(root, target)
    move._remember(folder, manifest, root, src_rel, before)
    move._remember(folder, manifest, root, dst_rel, None, dirs)
    wrote = False
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with open(target, "xb") as out:
            wrote = True
            out.write(before)
        if target.read_bytes() != before:
            raise OSError("the bytes read back from the new path differ")
        os.unlink(source)
    except OSError as exc:
        if wrote and source.is_file():  # Neither: the new file goes, the original stays.
            target.unlink(missing_ok=True)
            for relative in dirs:
                try:
                    (root / relative).rmdir()
                except OSError:
                    break
        raise ReadError(500, f"The rename was not applied: {exc}.") from exc
    after = target.read_bytes()
    files[src_rel].update(sha256_written=None, deleted=True)
    files[dst_rel]["sha256_written"] = edit._sha256(after)
    edit._save_manifest(folder, manifest)
    lines = len(text.splitlines())
    return {
        "op": "rename",
        "path": src_rel,
        "to_path": dst_rel,
        "moved_sha256": edit._sha256(before),
        "bytes": len(after),
        "lines": lines,
        "checked": checker,
        "source": {"path": src_rel, "sha256_before": edit._sha256(before), "sha256_after": None, "deleted": True},
        "target": {"path": dst_rel, "sha256_before": None, "sha256_after": edit._sha256(after),
                   "lines": lines, "created": True},
    }


def _walk(root: Path, target: Path, files: Dict[str, Any]) -> tuple:
    """What a folder holds, deepest first: the files the session created and
    may remove (path, sha256, lines), what is in the way, and the folders."""
    removable: List[tuple] = []
    blockers: List[str] = []
    folders: List[Path] = []
    seen = 0
    # Top-down, so the bound holds before a large tree is read; a symlinked
    # folder is listed, never entered (``followlinks`` is off).
    for current, dirnames, filenames in os.walk(target):
        here = Path(current)
        seen += len(dirnames) + len(filenames)
        if seen > FOLDER_MAX_ENTRIES:
            raise ReadError(413, f"{_relative(root, target)} holds more than {FOLDER_MAX_ENTRIES} entries; "
                                 "a folder deleted with the edit tool is nearly empty.")
        for name in sorted(dirnames):
            if (here / name).is_symlink():
                blockers.append(f"{_relative(root, here / name)} (a symlink)")
        for name in sorted(filenames):
            entry = here / name
            relative = _relative(root, entry)
            known = files.get(relative)
            if workspace_read.is_sensitive(root, entry):  # Never named, as find never lists it.
                blockers.append("a file that may hold secrets")
            elif entry.is_symlink() or not entry.is_file():
                blockers.append(f"{relative} (not a regular file)")
            elif known is None or known.get("original") is not None:
                blockers.append(relative)
            elif entry.stat().st_size > edit.EDIT_MAX_BYTES:  # Never read whole.
                blockers.append(f"{relative} (changed outside the edit tool)")
            else:
                data = entry.read_bytes()
                if edit._sha256(data) != known.get("sha256_written"):
                    blockers.append(f"{relative} (changed outside the edit tool)")
                else:
                    lines = len(data.decode("utf-8", errors="replace").splitlines())
                    removable.append((relative, entry, edit._sha256(data), lines))
        folders.append(here)
    return removable, blockers, folders[::-1]  # A folder after everything under it.


def delete_folder(workspace_path: str, data: Dict[str, Any], resolve) -> Dict[str, Any]:
    """Remove the folder ``path`` once nothing is left in it but what this session created."""
    root = workspace_read._root(workspace_path)
    folder = edit._session_folder(data.get("session"))
    path = data.get("path")
    target = _plain(root, path, resolve)
    if target == root:
        raise ReadError(400, "The project folder itself is never deleted.")
    if not target.is_dir():
        raise ReadError(404, f"No such folder: {path}")
    if _secret_folder(root, target):
        raise ReadError(403, f"A folder that may hold secrets is never deleted: {path}")
    relative = _relative(root, target)
    manifest, files = move._session(folder, root)
    removable, blockers, folders = _walk(root, target, files)
    if blockers:
        shown = ", ".join(blockers[:BLOCKERS_SHOWN])
        more = f" and {len(blockers) - BLOCKERS_SHOWN} more" if len(blockers) > BLOCKERS_SHOWN else ""
        raise ReadError(
            409,
            f"{relative} still holds what this task did not create: {shown}{more}. Delete each emptied "
            "file first (workspace__delete); a folder is deleted only once nothing is left in it but files "
            "this task created. A person deletes a folder that still has content.",
        )
    created = {d for e in files.values() if e.get("original") is None for d in e.get("created_dirs") or []}
    recorded = manifest.setdefault("folders", {})
    manifest["workspace_root"] = str(root)
    removed_files: List[Dict[str, Any]] = []
    removed_folders: List[str] = []
    try:
        for entry_rel, entry, sha, lines in removable:
            os.unlink(entry)
            files[entry_rel].update(sha256_written=None, deleted=True)
            removed_files.append({"path": entry_rel, "sha256": sha, "lines": lines})
        for here in folders:  # Deepest first; rmdir refuses one something entered meanwhile.
            here.rmdir()
            here_rel = _relative(root, here)
            # A folder that existed before the session keeps that, however often it is removed.
            recorded.setdefault(here_rel, {"existed": here_rel not in created})
            removed_folders.append(here_rel)
    except OSError as exc:
        raise ReadError(409, f"{relative} changed while it was being deleted ({exc}); removed so far: "
                             f"{', '.join(removed_folders) or 'no folder'}.") from exc
    finally:
        edit._save_manifest(folder, manifest)
    return {
        "op": "delete_folder",
        "path": relative,
        "deleted": True,
        "existed": bool(recorded[relative]["existed"]),
        "folders": removed_folders,
        "files": removed_files,
    }


def folders_gone(root: Path, manifest: Dict[str, Any], resolve) -> List[Dict[str, Any]]:
    """The folders that existed before the session and that it removed, as
    ``finish`` finds them before it restores anything: still gone or not."""
    found = []
    for relative, entry in sorted((manifest.get("folders") or {}).items()):
        if entry.get("existed"):
            target = edit._saved_target(root, relative, resolve)
            found.append({"path": relative, "target": target,
                          "gone": target is not None and not os.path.lexists(target)})
    return found


def put_folders_back(found: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Each folder of *found* back on disk, shallowest first, once the files
    are restored; the reports of those the session left deleted (``deleted``,
    delivered as a ``delete_folder`` entry) or could not put back (``error``)."""
    reports = []
    for item in sorted(found, key=lambda f: f["path"].count("/")):
        report: Dict[str, Any] = {"path": item["path"], "folder": True, "deleted": item["gone"]}
        target = item["target"]
        if target is None:
            report.update(deleted=False, error="the path no longer leads to the folder the edit tool removed; nothing was restored")
        else:
            try:
                target.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                report.update(deleted=False, error=f"the folder could not be put back: {exc}")
            report["restored"] = target.is_dir() and not target.is_symlink()
        if report["deleted"] or "error" in report:
            reports.append(report)
    return reports


def in_order(files: list) -> list:
    """A delivery's entries with its folder deletions last, deepest first: each
    folder is removed after the files the same delivery deletes from it."""
    def key(entry: Any) -> tuple:
        folder = isinstance(entry, dict) and entry.get("delete_folder") is True
        return (folder, -str(entry.get("path") or "").count("/") if folder else 0)
    return sorted(files, key=key)


def deliver_delete_folder(root: Path, target: Path, requested: str) -> Dict[str, Any]:
    """A delivery's ``delete_folder`` entry (``write_files``): the folder is
    removed only when it is a real folder reached with no symlink, may not
    hold secrets and is empty (``rmdir``). ``deleted_folder``, or
    ``rejected_delete_folder`` with the reason; nothing else is touched."""
    report: Dict[str, Any] = {"path": requested, "absolute_path": str(target), "folder": True}
    if target != root.joinpath(*Path(requested).parts) or target.is_symlink() or not target.is_dir():
        return {**report, "status": "rejected_delete_folder", "error": "no such folder reached without a symlink"}
    if _secret_folder(root, target):
        return {**report, "status": "rejected_delete_folder", "error": "a folder that may hold secrets is never deleted"}
    try:
        target.rmdir()
    except OSError:
        return {**report, "status": "rejected_delete_folder", "error": "the folder is not empty; it was left as it is"}
    return {**report, "status": "deleted_folder"}
