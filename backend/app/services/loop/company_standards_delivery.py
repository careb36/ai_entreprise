"""A company's standards at a task's start and at its delivery (issue #700,
part 2 and the review of #790; ``docs/archive/design/COMPANY_STANDARDS.md``
§3.2, §3.3, §4, §10, §12 decisions 4 and 5).

- **The pin.** ``pinned`` gives the set version a task is judged by. The
  first call settles it (``backlog_items.company_standards_pinned_at``,
  migration 0067): the version in force then, or none. Every later call,
  every re-attempt, keeps what was settled, so an Owner activating a version
  never changes the rule an unfinished task is judged by, including a task
  that started with no set in force, which stays judged by the catalogue
  alone. A task settles when it starts (its first prompt, ``prompt_section``,
  the task worker's and a console producer's alike) or at its first delivery.
- **The prompt.** ``prompt_section``: the standards of the pinned set that
  bind the agent's role, after the catalogue's section and before the
  company's procedures.
- **The delivery.** ``observe`` records ``evidence["company_standards"]``,
  which the Verifier's ``company_standards`` check reads
  (``evidence/company_standards_verdict.py``). A pin that cannot be read is
  recorded as an ``error``: the check is then ``unverifiable`` and held,
  never silently the catalogue alone.

  * ``read``: the bytes a ``forbid_pattern`` or ``max_lines`` standard needs
    of a written file the backend cannot confirm itself (an edit block, a
    file the autofix changed after it was written), read fresh at the
    delivery's commit, else from the working tree (``workspace.git.read_at``,
    ``worktree``); the sha256 is computed here. Unreadable: ``unverifiable``.
  * ``guards``: each guard of the pinned set re-hashed **here** from bytes
    the daemon sent and compared with the digest stored at activation (§12
    decision 5): at the delivery's commit when there is one, and always from
    the working tree as it is after the delivery's tests, which mount it
    writable. ``same`` only when every reading is the activated one;
    otherwise ``changed`` (with the files) or ``unread``.
  * ``runs``: each applicable ``command`` standard run in its folder in the
    delivery's sandbox through the workspace's entry point
    (``delivery_commands``), the output's sha256 computed here. Right before
    each one its guards are read from the working tree again; it runs only
    when they are the activated bytes. Never run when the sandbox is not
    isolated (decision 4: the requested mode is ``container`` or ``bwrap``,
    or the daemon's floor makes it so; the reply's mode is judged again by
    the Verifier), when its folder is not shell-safe, with the delivery
    tests off or when the files were not written; ``not_run`` says why, and
    the standard is then ``unverifiable``.

Nothing a producer says is read. A failure to observe is recorded and the
check reads it as ``unverifiable``; it never stops the delivery.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import logging
from datetime import UTC, datetime
from typing import Any

from config import settings
from models import BacklogItem
from sqlmodel import Session

from services.contracts import company_standards as schema
from services.evidence import company_standards_check as judge
from services.evidence import company_standards_verdict as verdict
from services.platform import company_standards_setting as setting
from services.workspace import delivery_commands, workspace_daemon
from services.workspace.project_profile import Context

logger = logging.getLogger(__name__)

READ_AT = "workspace.git.read_at"
TIMEOUT_SECONDS = 30.0
ISOLATED = setting.ISOLATED
# Bytes the record keeps of files read fresh; past it, ``budget``.
READ_BUDGET = 4 * 1024 * 1024
RUN_KIND = "company_standard"


def _snapshot(row: Any, kept: bool) -> dict[str, Any] | None:
    if row is None:
        return None
    return {
        "set_id": row.id,
        "version": row.version,
        "sha256": row.sha256,
        "source_commit": row.source_commit,
        "pin": "kept" if kept else "pinned",
        "standards": (row.parsed or {}).get("standards") or [],
        "guard_hashes": row.guard_hashes or {},
    }


def pinned(engine: Any, company_id: int | None, item_id: int | None) -> dict | None:
    """The set the task is judged by, settling it on the first call (module
    docstring); None: judged by the catalogue alone."""
    if company_id is None or item_id is None:
        return None
    with Session(engine) as session:
        item = session.get(BacklogItem, item_id)
        if item is None:
            return None
        if item.company_standard_set_id is not None:
            row = setting.by_id(session, company_id, item.company_standard_set_id)
            return _snapshot(row, kept=True) or {
                "set_id": item.company_standard_set_id,
                "error": "the pinned version is not in the platform's record",
                "standards": [],
                "guard_hashes": {},
            }
        if item.company_standards_pinned_at is not None:
            return None  # Started with no set in force: the catalogue alone.
        row = setting.in_force(session, company_id)
        item.company_standard_set_id = row.id if row is not None else None
        item.company_standards_pinned_at = datetime.now(UTC).replace(tzinfo=None)
        session.add(item)
        session.commit()
        return _snapshot(row, kept=False)


def prompt_section(
    engine: Any, company_id: int | None, item_id: int | None, role: str | None
) -> str:
    """The "Company standards" section for the task's pinned set; best effort."""
    try:
        pin = pinned(engine, company_id, item_id)
    except Exception as exc:  # noqa: BLE001 - The prompt runs without it; the delivery pins.
        logger.warning("Company standards unavailable for item=%s: %s", item_id, exc)
        return ""
    return verdict.prompt_section(pin["standards"], role) if pin else ""


def _decoded(entry: dict[str, Any]) -> bytes | None:
    if entry.get("status") != "present":
        return None
    try:
        return base64.b64decode(str(entry.get("content_b64") or ""), validate=True)
    except (binascii.Error, ValueError):
        return None


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


async def _read(
    nats_client: Any,
    root: str,
    paths: list[str],
    folders: list[str],
    commit: str | None = None,
) -> dict[str, Any]:
    """``workspace.git.read_at`` at *commit*, or of the working tree; a reply
    for anything else (another commit, an older daemon that ignored
    ``worktree`` and read the default branch) is refused."""
    payload: dict[str, Any] = {
        "workspace_root": root,
        "paths": paths,
        "folders": folders,
    }
    payload.update({"commit": commit} if commit else {"worktree": True})
    reply = await workspace_daemon.daemon_request(
        nats_client, READ_AT, payload, TIMEOUT_SECONDS
    )
    ok = isinstance(reply, dict) and (
        reply.get("commit") == commit if commit else reply.get("worktree") is True
    )
    if not ok:
        raise workspace_daemon.DaemonError(502, "the daemon read something else")
    return reply


def guard_state(
    activated: dict[str, Any], seen: dict[str, str] | None, method: str
) -> dict[str, Any]:
    """Pure: one guard's re-hash against its activation (*seen*: path → sha256
    computed here; None when it could not be read)."""
    before = activated.get("files") or {}
    out: dict[str, Any] = {"activated": activated.get("sha256"), "method": method}
    if seen is None:
        return {**out, "status": "unread", "observed": None}
    digest = schema.guard_digest(seen) if seen else None
    changed = sorted(p for p in {*before, *seen} if before.get(p) != seen.get(p))[:20]
    status = "same" if digest == activated.get("sha256") and not changed else "changed"
    return {**out, "status": status, "observed": digest, "changed": changed}


def combined(states: list[dict[str, Any]]) -> dict[str, Any]:
    """Pure: one guard over its readings: ``changed`` if any is, else
    ``unread`` if any is or there is none, else ``same``."""
    seen = {s.get("status") for s in states}
    status = (
        "changed" if "changed" in seen else ("same" if seen == {"same"} else "unread")
    )
    changed = sorted({p for s in states for p in s.get("changed") or []})[:20]
    return {"status": status, "changed": changed, "readings": states}


def _folder_hashes(folder: dict[str, Any], exclude: list[str]) -> dict[str, str] | None:
    """Every file under a guard, hashed here; None when one could not be read
    (a symbolic link, too large), {} when nothing is there."""
    if folder.get("status") != "present":
        return {}
    files: dict[str, str] = {}
    for entry in folder.get("files") or []:
        if not isinstance(entry, dict):
            return None
        path = str(entry.get("path") or "")
        if schema.excluded(path, exclude):
            continue
        data = _decoded(entry)
        if data is None:
            return None
        files[path] = _sha(data)
    return files


def guard_states(
    pin: dict[str, Any], reply: dict[str, Any] | None, method: str, paths: list[str]
) -> dict[str, dict[str, Any]]:
    """Pure: each guard of *paths* read in *reply* (None: unread)."""
    folders = {
        f.get("path"): f
        for f in (reply or {}).get("folders") or []
        if isinstance(f, dict)
    }
    out = {}
    for spec in schema.guard_specs(pin["standards"]):
        if spec["path"] not in paths:
            continue
        folder = folders.get(spec["path"])
        seen = _folder_hashes(folder, spec.get("exclude") or []) if folder else None
        activated = pin["guard_hashes"].get(spec["path"]) or {}
        out[spec["path"]] = guard_state(activated, seen, method)
    return out


def read_entries(reply: dict[str, Any] | None, paths: list[str]) -> dict[str, Any]:
    """Pure: the ``read`` record of *paths* from *reply*, hashed here."""
    read, left = {p: {"status": "unread"} for p in paths}, READ_BUDGET
    for entry in (reply or {}).get("files") or []:
        if not isinstance(entry, dict) or entry.get("path") not in read:
            continue
        data = _decoded(entry)
        if data is None:
            read[entry["path"]] = {"status": str(entry.get("status") or "unread")}
        elif len(data) > left:
            read[entry["path"]] = {"status": "budget"}
        else:
            left -= len(data)
            read[entry["path"]] = {
                "status": "present",
                "sha256": _sha(data),
                "content_b64": base64.b64encode(data).decode("ascii"),
            }
    return read


async def _try_read(nats_client, root, paths, folders, commit=None):
    if not root or (not paths and not folders):
        return {"files": [], "folders": []} if root else None
    try:
        return await _read(nats_client, str(root), paths, folders, commit)
    except Exception as exc:  # noqa: BLE001 - Unread: the check is unverifiable.
        logger.warning("Company standards: nothing read (%s): %s", commit, exc)
        return None


async def _run_commands(
    ctx: Context,
    pin: dict[str, Any],
    obs: judge.Observation,
    record: dict[str, Any],
    why_not: str | None,
    floor: str,
) -> None:
    commands = [
        s
        for s in pin["standards"]
        if s.get("kind") == "command" and judge.applies(s, obs)
    ]
    if not commands:
        return
    box, unavailable = (
        (None, None) if why_not else await delivery_commands.sandbox_box(ctx)
    )
    mode = str((box or {}).get("mode") or "")
    if (
        not why_not
        and box is not None
        and mode not in ISOLATED
        and floor not in ISOLATED
    ):
        why_not = (
            "host_sandbox: a command standard runs only in container or bwrap; "
            f"the company asks for {mode or 'host'!r} and the daemon's floor is "
            f"{floor or 'none'!r}"
        )
    root = ctx.evidence.get("workspace_root")
    for standard in commands:
        sid, folder = standard["id"], standard.get("folder")
        if why_not:
            record["not_run"][sid] = why_not
            continue
        if folder is not None and not schema.safe_folder(folder):
            record["not_run"][sid] = f"unsafe_folder: {folder!r} is not shell-safe"
            continue
        # The guards as the disk holds them now, right before the run.
        guards = [g["path"] for g in standard.get("guards") or []]
        reply = await _try_read(ctx.nats, root, [], guards)
        for path, state in guard_states(pin, reply, "before_run", guards).items():
            entry = record["guards"].setdefault(path, combined([]))
            record["guards"][path] = combined([*entry.get("readings", []), state])
        states = {(record["guards"].get(g) or {}).get("status") for g in guards}
        if "changed" in states:
            record["not_run"][sid] = verdict.GUARD_CHANGED
        elif states - {"same"}:
            record["not_run"][sid] = verdict.GUARD_UNREAD
        else:
            run, _output = await delivery_commands.run_in_folder(
                ctx, RUN_KIND, folder, standard["command"], box, unavailable
            )
            record["runs"][sid] = {**run, "standard": sid}


async def observe(
    nats_client: Any,
    engine: Any,
    sprint: dict[str, Any],
    item_id: int | None,
    evidence: dict[str, Any] | None,
    targets: list[dict[str, Any]],
    written_outcome: str,
) -> None:
    """Put ``company_standards`` on *evidence* for a task that pinned a set.
    *written_outcome* is ``files_written``'s (``pass`` when every file was
    written as sent)."""
    if evidence is None:
        return
    try:
        pin = await asyncio.to_thread(pinned, engine, sprint.get("company_id"), item_id)
    except Exception as exc:  # noqa: BLE001 - Recorded: unverifiable and held, never the catalogue alone.
        logger.warning(
            "Company standards pin unavailable for item=%s: %s", item_id, exc
        )
        evidence[verdict.EVIDENCE_KEY] = {
            "set_id": None,
            "error": f"the pin could not be read ({type(exc).__name__})",
        }
        return
    if pin is None:
        return
    record: dict[str, Any] = {
        k: pin.get(k)
        for k in ("set_id", "version", "sha256", "source_commit", "pin", "error")
        if pin.get(k) is not None
    }
    record.update(read={}, guards={}, runs={}, not_run={})
    evidence[verdict.EVIDENCE_KEY] = record
    writes = [w for w in evidence.get("workspace_writes") or [] if isinstance(w, dict)]
    written = [w["path"] for w in writes if w.get("status") == "written"]
    deleted = [w["path"] for w in writes if w.get("status") == "deleted"]
    texts = verdict.confirmed_texts(evidence, targets)
    unread = [
        p for p in judge.dry_run_targets(pin["standards"], written) if p not in texts
    ]
    guards = list(pin["guard_hashes"])
    git = evidence.get("git") if isinstance(evidence.get("git"), dict) else {}
    commit = git.get("commit")
    root = evidence.get("workspace_root")
    states: dict[str, list[dict[str, Any]]] = {g: [] for g in guards}
    at_commit = None
    if commit:
        repo = git.get("repository") or root
        at_commit = await _try_read(nats_client, repo, unread, guards, str(commit))
        for path, state in guard_states(pin, at_commit, "commit", guards).items():
            states[path].append(state)
        record["read"] = read_entries(at_commit, unread)
        record["commit"] = commit
    disk = await _try_read(nats_client, root, [] if commit else unread, guards)
    for path, state in guard_states(pin, disk, "worktree", guards).items():
        states[path].append(state)
    if not commit:
        record["read"] = read_entries(disk, unread)
    record["guards"] = {g: combined(s) for g, s in states.items()}
    obs = judge.Observation(
        written=written, deleted=deleted, declared=[t["path"] for t in targets]
    )
    why_not = None
    if not settings.DELIVERY_TESTS_ENABLED:
        why_not = "the delivery tests are off (DELIVERY_TESTS_ENABLED)"
    elif written_outcome != "pass":
        why_not = "the delivery's files were not written as sent"
    floor = str((disk or {}).get("sandbox_required") or "").strip().lower()
    ctx = Context(nats_client, sprint, evidence, engine)
    await _run_commands(ctx, pin, obs, record, why_not, floor)
