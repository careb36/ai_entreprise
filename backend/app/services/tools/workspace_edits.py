"""The edit tool's backend side: where it may write, each edit, and what it delivers.

``workspace__edit`` (SWE-agent's edit with a check before applying, MIT) asks
the daemon to change a line range or one SEARCH/REPLACE block of an existing
file; the daemon applies it only if the file still parses
(``vscode-daemon/workspace_edit.py``). Each applied edit is an observation on
the run's evidence: the path, the sha256 before and after, the checker.

The edits are a working copy for the task's tool loop. When the loop ends
(``WorkspaceToolbox.close`` → ``finish``) the daemon answers with each edited
file's final text and puts the original back; the task worker then delivers
those texts with the answer's files (``with_tool_edits``) through
``workspace.generate``, so the daemon's diff, the Git commit, the delivery
tests and the Verifier see the change as any delivery's. An edit that never
reaches a delivery never stays on disk.

Where: only the task's own worktree (prepared before the first turn,
``task_worktree``), or a project without the Git workflow (where deliveries
write anyway); never the person's checkout of a company that delivers on
branches (``allowed``).

Beside it, each when every daemon announces what it needs (``tree_offer``):
``workspace__move`` and ``workspace__delete`` (lines between files, an emptied
file), ``workspace__rename`` (a whole file, the same bytes, issue #832) and
``workspace__delete_folder`` (a folder holding nothing but what the session
created; delivered as ``delete_folder``, ``folder_deletions``).
"""

from __future__ import annotations

import logging
from typing import Any

from services.contracts.manifest import ALLOWED_ARTIFACT_EXTENSIONS
from services.tools import (
    developer_tool_replies,
    developer_tool_schemas,
    docs_write_policy,
    edit_lint,
    mcp_tools,
    program_runs,
)
from services.workspace import daemon_liveness

logger = logging.getLogger("fabrique-task-worker")

EDIT_TIMEOUT_SECONDS = 30.0
EDIT_FIELDS = ("path", "start_line", "end_line", "new_text", "search", "replace")
MOVE_FIELDS = ("path", "start_line", "end_line", "to_path", "to_line")
MOVE, DELETE = developer_tool_schemas.MOVE, developer_tool_schemas.DELETE
RENAME, DELETE_FOLDER = (
    developer_tool_schemas.RENAME,
    developer_tool_schemas.DELETE_FOLDER,
)
# Each tool beside edit: the request fields it sends and the daemon's
# observation fields it keeps (``vscode-daemon/workspace_move.py``,
# ``workspace_tree.py``).
TREE_FIELDS = {
    MOVE: MOVE_FIELDS,
    DELETE: ("path",),
    RENAME: ("path", "to_path"),
    DELETE_FOLDER: ("path",),
}
TREE_KEPT = {
    MOVE: ("path", "to_path", "moved_lines", "moved_sha256", "source", "target"),
    DELETE: ("path", "deleted", "sha256_before"),
    RENAME: ("path", "to_path", "moved_sha256", "bytes", "lines", "source", "target"),
    DELETE_FOLDER: ("path", "deleted", "existed", "folders", "files"),
}


def allowed(bridge: dict[str, Any], company_id: int, root: str, engine: Any) -> bool:
    """Whether the edit tool may write under *root*."""
    try:
        if root != bridge["resolve_root"](company_id):
            return True  # The task's own worktree.
        if engine is None:
            return False
        from models.company import Company
        from sqlmodel import Session

        with Session(engine) as session:
            company = session.get(Company, company_id)
            return company is not None and not company.git_workflow
    except Exception as exc:  # noqa: BLE001 - Unknown: no edits.
        logger.warning("Could not tell where edits may go: %s", exc)
        return False


def delivery_suffixes() -> set[str]:
    """The file types a delivery writes: an edit to another would be dropped."""
    return set(ALLOWED_ARTIFACT_EXTENSIONS)


def _deliverable(box: Any, path: str) -> None:
    """Refuse a file a delivery would not write: the change would be dropped."""
    docs_write_policy.check(box, path)  # A documentation task writes docs only.
    suffix = (
        "." + path.rsplit(".", 1)[-1].lower() if "." in path.rsplit("/", 1)[-1] else ""
    )
    if box.edit_suffixes is not None and suffix not in box.edit_suffixes:
        raise RuntimeError(
            f"a delivery does not write {suffix or 'such'} files: {path}"
        )


# The abilities move and delete need on every daemon (vscode-daemon/abilities.py).
MOVE_ABILITIES = (
    ("workspace.edit", "move"),
    ("workspace.edit", "delete"),
    ("workspace.generate", "delete"),
)
# A rename is delivered as the source's deletion and the target's write.
RENAME_ABILITIES = (("workspace.edit", "rename"), ("workspace.generate", "delete"))
FOLDER_ABILITIES = (
    ("workspace.edit", "delete_folder"),
    ("workspace.generate", "delete_folder"),
)
NOT_HERE = (
    "edits are not allowed here: the person's checkout of a company that "
    "delivers on branches (the task's worktree is prepared before the first "
    "turn only when every daemon announces it, else made at its first delivery)"
)


def not_announced(what: str) -> str:
    """Why a tool is withheld when the daemons announce they lack *what*."""
    return (
        f"the workspace daemon does not announce {what} (an older daemon: "
        "restart it from this checkout)"
    )


def not_heard(what: str) -> str:
    """Why a tool is withheld when no announcement of *what* was heard."""
    return (
        f"no heartbeat announcing {what} observed (none since the backend "
        "started, an older daemon among them, or the daemons disagree)"
    )


NOT_ANNOUNCED = not_announced("move and delete")
NOT_HEARD = not_heard("move and delete")


def tree_offer(
    can_edit: bool, abilities: tuple[tuple[str, str], ...], what: str
) -> tuple[bool, str | None]:
    """Whether to offer a tool beside edit, and why not: only where edits may
    go and when every daemon announces each of *abilities*, so an older one
    never misreads the operation. The announcement is the daemons' claim."""
    if not can_edit:
        return False, NOT_HERE
    verdicts = [daemon_liveness.announces(s, f) for s, f in abilities]
    if all(v is True for v in verdicts):
        return True, None
    return False, not_announced(what) if False in verdicts else not_heard(what)


def move_offer(can_edit: bool) -> tuple[bool, str | None]:
    """Whether to offer move and delete, and why not (``tree_offer``)."""
    return tree_offer(can_edit, MOVE_ABILITIES, "move and delete")


def offer_move(box: Any) -> None:
    """Set *box*'s ``can_move``, ``can_rename`` and ``can_delete_folder``, each
    with why not (``move_withheld``, ``rename_withheld``,
    ``delete_folder_withheld``), from ``tree_offer``."""
    box.can_move, box.move_withheld = move_offer(box.can_edit)
    box.can_rename, box.rename_withheld = tree_offer(
        box.can_edit, RENAME_ABILITIES, RENAME
    )
    box.can_delete_folder, box.delete_folder_withheld = tree_offer(
        box.can_edit, FOLDER_ABILITIES, DELETE_FOLDER
    )


def offers(box: Any, tool: str) -> bool:
    """Whether *box* offers *tool*, one of the tools beside edit."""
    if tool in (MOVE, DELETE):
        return bool(box.can_move)
    if tool == RENAME:
        return bool(getattr(box, "can_rename", False))
    return tool == DELETE_FOLDER and bool(getattr(box, "can_delete_folder", False))


def tree_schemas(box: Any) -> list[dict[str, Any]]:
    """The schemas of the tools beside edit that *box* offers."""
    schemas = list(developer_tool_schemas.STRUCTURE_SCHEMAS) if box.can_move else []
    if offers(box, RENAME):
        schemas.append(developer_tool_schemas.RENAME_SCHEMA)
    if offers(box, DELETE_FOLDER):
        schemas.append(developer_tool_schemas.DELETE_FOLDER_SCHEMA)
    return schemas


def can_move(can_edit: bool) -> bool:
    """Whether to offer move and delete (``move_offer`` without the reason)."""
    return move_offer(can_edit)[0]


def offered(toolbox: Any) -> dict[str, Any]:
    """The tools this run's loop offers, by name, and the workspace's write
    tools it withheld with why: the backend's own decision, an observation
    for the run's evidence (``observe_tools``). Empty without a toolbox."""
    try:
        names = sorted(str(s["function"]["name"]) for s in toolbox.schemas())
    except Exception as exc:  # noqa: BLE001 - No toolbox, or none readable: nothing recorded.
        if toolbox is not None:
            logger.warning("Could not list the tools offered: %s", exc)
        return {}
    box = getattr(toolbox, "workspace", toolbox)
    withheld: dict[str, str] = {}
    if box is not None and hasattr(box, "can_edit"):
        for tool, why in (
            (developer_tool_schemas.EDIT, NOT_HERE),
            (MOVE, getattr(box, "move_withheld", None)),
            (DELETE, getattr(box, "move_withheld", None)),
            (RENAME, getattr(box, "rename_withheld", None)),
            (DELETE_FOLDER, getattr(box, "delete_folder_withheld", None)),
        ):
            name = f"{developer_tool_schemas.SERVER}{mcp_tools.TOOL_NAME_SEP}{tool}"
            shown = (
                box.can_edit
                if tool == developer_tool_schemas.EDIT
                else offers(box, tool)
            )
            if not shown:
                withheld[name] = NOT_HERE if not box.can_edit else (why or NOT_HERE)
    if box is not None and getattr(box, "program_withheld", None):
        withheld[program_runs.NAME] = box.program_withheld  # Declared, not offered.
    return {"names": names, "withheld": withheld}


def move_note(offer: dict[str, Any]) -> str:
    """The prompt's word on moving code and renaming files, when offered."""
    names = offer.get("names", [])
    sep = f"{developer_tool_schemas.SERVER}{mcp_tools.TOOL_NAME_SEP}"
    note = developer_tool_schemas.MOVE_NOTE if f"{sep}{MOVE}" in names else ""
    if f"{sep}{RENAME}" in names:
        note = (note or "\n\n## Renaming files") + developer_tool_schemas.RENAME_NOTE
    return note


def structure(
    box: Any, tool: str, arguments: dict[str, Any], extra: dict[str, Any]
) -> str:
    """A move of lines, the deletion of an emptied file, the rename of a whole
    file or the deletion of a folder through the daemon
    (``vscode-daemon/workspace_move.py``, ``workspace_tree.py``); *extra* gets
    the daemon's observation: the moved bytes' sha256 and both files' hashes,
    the deleted file's, or the folders and files removed with their sha256."""
    request = {k: arguments[k] for k in TREE_FIELDS[tool] if k in arguments}
    if tool == DELETE_FOLDER:  # A folder has no file type: the docs scope only.
        docs_write_policy.check(box, str(request.get("path") or ""))
    else:
        for key in ("path", "to_path"):
            if key in request:
                _deliverable(box, str(request[key] or ""))
    box.edits_made = True
    reply = box.requester(
        "workspace.edit",
        {"workspace_root": box.workspace_root, "session": box.edit_session, "op": tool}
        | request,
        EDIT_TIMEOUT_SECONDS,
    )
    extra.update({key: reply.get(key) for key in TREE_KEPT[tool]})
    if tool == DELETE:
        return (
            f"Deleted {reply.get('path')}; the deletion is delivered when you finish."
        )
    if tool == RENAME:
        return (
            f"Renamed {reply.get('path')} to {reply.get('to_path')}: {reply.get('lines')} "
            f"lines, the same bytes (sha256 {str(reply.get('moved_sha256'))[:12]}). "
            "Both are delivered when you finish."
        )
    if tool == DELETE_FOLDER:
        removed = [str(f.get("path")) for f in reply.get("files") or []]
        return (
            f"Deleted the folder {reply.get('path')}"
            + (
                f" with the files you created there: {', '.join(removed)}"
                if removed
                else ""
            )
            + (
                "; the deletion is delivered when you finish."
                if reply.get("existed")
                else "; it was yours, so there is nothing to deliver."
            )
        )
    target = reply.get("target") or {}
    return (
        f"Moved {reply.get('moved_lines')} lines from {reply.get('path')} to "
        f"{reply.get('to_path')}{' (a new file)' if target.get('created') else ''}; "
        f"{reply.get('path')} has {(reply.get('source') or {}).get('lines')} lines now. "
        f"Lines {reply.get('first_line')}–{reply.get('last_line')} of {reply.get('to_path')}:\n"
        + str(reply.get("text") or "")
    )


def deletions(edited: Any) -> list[dict[str, Any]]:
    """The files the session deleted, as delivery entries. ``sha256_expected``
    is the original's sha256 the daemon itself reported at finish, never the
    model's: the delivery deletes the file only while it still holds those bytes."""
    return [
        {"path": f["path"], "delete": True, "sha256_expected": f["sha256_original"]}
        for f in edited or []
        if isinstance(f, dict)
        and f.get("deleted")
        and not f.get("error")
        and isinstance(f.get("path"), str)
        and isinstance(f.get("sha256_original"), str)
    ]


def folder_deletions(edited: Any) -> list[dict[str, Any]]:
    """The folders the session deleted that existed before it, as delivery
    entries, deepest first: the daemon reported each at finish (``folders``),
    put it back, and the delivery removes it only while it is an empty real
    folder, after the delivery's own file deletions."""
    rows = [
        {"path": f["path"], "delete_folder": True}
        for f in edited or []
        if isinstance(f, dict)
        and f.get("folder")
        and f.get("deleted")
        and not f.get("error")
        and isinstance(f.get("path"), str)
    ]
    return sorted(rows, key=lambda r: -r["path"].count("/"))


def edit(box: Any, arguments: dict[str, Any], extra: dict[str, Any]) -> str:
    """One edit through the daemon; *extra* gets the observation's fields."""
    path = str(arguments.get("path") or "")
    _deliverable(box, path)
    request = {k: arguments[k] for k in EDIT_FIELDS if k in arguments}
    box.edits_made = True
    reply = box.requester(
        "workspace.edit",
        {"workspace_root": box.workspace_root, "session": box.edit_session} | request,
        EDIT_TIMEOUT_SECONDS,
    )
    extra.update(
        {
            key: reply.get(key)
            for key in (
                "path",
                "sha256_before",
                "sha256_after",
                "bytes",
                "lines",
                "checked",
            )
        }
    )
    # The linter's errors in the same turn (``services/edit_lint.py``), ahead
    # of the edited window so the result's cut never drops them.
    lint = edit_lint.after_edit(box, str(reply.get("path") or path), reply, extra)
    return (lint.strip() + "\n\n" if lint else "") + developer_tool_replies.edit_text(
        reply
    )


def finish(box: Any) -> None:
    """The edited files' final texts onto ``box.edited_files``, the originals
    back on disk. A daemon that cannot answer leaves the edits on disk,
    undelivered: ``box.finish_error`` and the log say so."""
    if not box.edits_made:
        return
    box.edits_made = False
    try:
        reply = box.requester(
            "workspace.edit.finish",
            {"workspace_root": box.workspace_root, "session": box.edit_session},
            EDIT_TIMEOUT_SECONDS,
        )
    except Exception as exc:  # noqa: BLE001 - Reported, never raised from close().
        box.finish_error = f"{type(exc).__name__}: {exc}"
        logger.warning("Could not finish the workspace edits: %s", exc)
        return
    # The files to deliver, and the ones the daemon left alone (someone saved
    # them meanwhile, or their path now leads elsewhere): kept to report. The
    # folders it put back follow, ``folder: true`` (``folder_deletions``).
    box.edited_files = [
        f
        for f in [*(reply.get("files") or []), *(reply.get("folders") or [])]
        if isinstance(f, dict)
        and (f.get("changed") or f.get("error") or f.get("deleted"))
    ]
    for f in box.edited_files:
        if f.get("error"):
            logger.warning("Edit of %s not delivered: %s", f.get("path"), f["error"])


def delivered(edited: Any) -> list[dict[str, Any]]:
    """The edited files a delivery writes: changed, with the daemon's text."""
    return [
        f
        for f in edited or []
        if isinstance(f, dict)
        and f.get("changed")
        and not f.get("error")
        and isinstance(f.get("path"), str)
        and isinstance(f.get("content"), str)
    ]


def with_tool_edits(targets: list[dict[str, Any]], edited: Any) -> list[dict[str, Any]]:
    """The delivery's files plus the ones the edit tool changed, with the
    text the daemon read back when the loop finished: an observation, not the
    model's claim. A file the answer delivers itself keeps its own block."""
    have = {t["path"] for t in targets}
    extra = [
        {
            "path": f["path"],
            "content": f["content"],
            "source": f.get("source") or "workspace_edit",
        }
        for f in delivered(edited)
        if f["path"] not in have
    ]
    return list(targets) + extra


def observe_tools(evidence: Any, agent: dict[str, Any]) -> Any:
    """The tool loop's observations onto the run's evidence, apart from the
    claims: the tools offered and withheld (``tools_offered``), the calls
    (``tool_calls``), the rounds the loop used, its limit and whether it was
    reached (``rounds_used``, ``rounds_max``, ``rounds_exhausted``), a call
    repeated with the same arguments (``repeat_chain``), the edited files'
    texts as the daemon
    read them back (``tool_edit_files``, scanned by the standards check and
    read back by the acceptance guard), the files and folders it deleted
    (``tool_edit_deletions``, ``tool_edit_folder_deletions``) and the edits it
    left alone (``tool_edit_conflicts``). Updates *evidence* in place, so a later
    re-verification of the same delivery keeps them."""
    calls, edits = agent.get("tool_calls"), agent.get("tool_edits") or []
    files = [
        {"path": f["path"], "content": f["content"], "sha256": f.get("sha256")}
        for f in delivered(edits)
    ]
    deleted = [
        {"path": d["path"], "sha256_original": d["sha256_expected"]}
        for d in deletions(edits)
    ]
    folders = [d["path"] for d in folder_deletions(edits)]
    conflicts = [
        {
            "path": f.get("path"),
            "error": f["error"],
            "conflict": bool(f.get("conflict")),
        }
        for f in edits
        if isinstance(f, dict) and f.get("error")
    ]
    console = agent.get("console_run")  # A console producer's run (console_producer).
    offered_tools = agent.get("tools_offered")
    loop = agent.get("tool_loop") or {}  # The tool loop's round count.
    if not (
        calls
        or loop
        or offered_tools
        or files
        or deleted
        or folders
        or conflicts
        or console
        or agent.get("console_skipped")
    ):
        return evidence
    evidence = evidence if isinstance(evidence, dict) else {}
    if console:
        evidence["console_run"] = console
    if agent.get("console_skipped"):  # Why the model produced it instead.
        evidence["console_producer_skipped"] = agent["console_skipped"]
    for key, value in (
        ("tool_calls", calls),
        ("tools_offered", offered_tools),
        ("tool_edit_files", files),
        ("tool_edit_deletions", deleted),
        ("tool_edit_folder_deletions", folders),
        ("tool_edit_conflicts", conflicts),
    ):
        if value:
            evidence[key] = value
    for key in ("rounds_used", "rounds_max", "rounds_exhausted", "repeat_chain"):
        if key in loop:
            evidence[key] = loop[key]
    return evidence
