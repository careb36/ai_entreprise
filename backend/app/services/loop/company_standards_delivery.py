"""A company's standards at a task's start and at its delivery (issue #700,
part 2; ``docs/archive/design/COMPANY_STANDARDS.md`` §3.2, §3.3, §4, §10,
§12 decisions 4 and 5).

- **The pin.** ``pinned`` gives the set version a task is judged by: the one
  it pinned (``backlog_items.company_standard_set_id``), else the version in
  force now, which it then pins. A task pins when it starts (its first
  prompt, ``prompt_section``) or at its first delivery; every re-attempt
  keeps it, so an Owner activating a new version never changes the rule an
  unfinished task is judged by (as workflow versions, WORKFLOWS §9). A task
  that started with no set in force stays judged by the catalogue alone.
- **The prompt.** ``prompt_section``: the standards of the pinned set that
  bind the agent's role, after the catalogue's section and before the
  company's procedures.
- **The delivery.** ``observe`` records ``evidence["company_standards"]``,
  which the Verifier's ``company_standards`` check reads
  (``evidence/company_standards_verdict.py``):

  * ``read``: the bytes a ``forbid_pattern`` or ``max_lines`` standard needs
    of a written file the backend cannot confirm from what it sent (an edit
    block), read at the delivery's commit (``workspace.git.read_at``); the
    sha256 is computed here. Without a commit they stay unread, and those
    standards are ``unverifiable``;
  * ``guards``: each guard of the pinned set re-hashed **here** from bytes
    the daemon sent (every file under it at the delivery's commit, excludes
    applied, a symbolic link refused) and compared with the digest stored at
    activation (§12 decision 5). Without a commit, the activated files with
    this delivery's observed writes laid over them, each written file hashed
    from the content the backend sent when the daemon read the same bytes
    back. ``same``, ``changed`` (with the files) or ``unread``;
  * ``runs``: each applicable ``command`` standard run in the delivery's
    sandbox through the workspace's entry point (``delivery_commands``), the
    output's sha256 computed here. Never run when one of its guards changed
    or could not be re-hashed (the code that decides was edited by the
    delivery), when the sandbox is not ``container`` or ``bwrap`` (decision
    4: never on the host), with the delivery tests off or when the files
    were not written; ``not_run`` says why, and the standard is then
    ``unverifiable``.

Nothing a producer says is read. A failure to observe is recorded and the
check reads it as ``unverifiable``; it never stops the delivery.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import logging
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
# Bytes the record keeps of files read at the commit; past it, ``budget``.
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
    """The set the task is judged by, pinning the one in force if it has none."""
    if company_id is None or item_id is None:
        return None
    with Session(engine) as session:
        item = session.get(BacklogItem, item_id)
        if item is None:
            return None
        if item.company_standard_set_id is not None:
            row = setting.by_id(session, company_id, item.company_standard_set_id)
            return _snapshot(row, kept=True)
        row = setting.in_force(session, company_id)
        if row is None:
            return None
        item.company_standard_set_id = row.id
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


async def _read_at(
    nats_client: Any, root: str, commit: str, paths: list[str], folders: list[str]
) -> dict[str, Any]:
    reply = await workspace_daemon.daemon_request(
        nats_client,
        READ_AT,
        {"workspace_root": root, "commit": commit, "paths": paths, "folders": folders},
        TIMEOUT_SECONDS,
    )
    if not isinstance(reply, dict) or reply.get("commit") != commit:
        raise workspace_daemon.DaemonError(502, "the daemon read another commit")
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


def _folder_hashes(folder: dict[str, Any], exclude: list[str]) -> dict[str, str] | None:
    """Every file under a guard at the commit, hashed here; None when one
    could not be read (a symbolic link, too large) or nothing is there."""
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


def overlay(
    activated: dict[str, Any],
    spec: dict[str, Any],
    evidence: dict[str, Any],
    sent: dict[str, str],
) -> dict[str, str] | None:
    """Pure: the guard's files after this delivery's observed writes, without
    a commit to read. A written file counts with the sha256 of the content
    the backend sent (*sent*) when the daemon read the same bytes back; a
    write whose bytes the backend does not know (an edit block) makes the
    guard unreadable."""
    files = dict(activated.get("files") or {})
    for w in evidence.get("workspace_writes") or []:
        path = w.get("path") if isinstance(w, dict) else None
        if not isinstance(path, str) or not verdict.touched_guards([path], [spec])[1]:
            continue
        if w.get("status") == "deleted":
            files.pop(path, None)
        elif w.get("status") == "written":
            if sent.get(path) is None or sent[path] != w.get("sha256"):
                return None
            files[path] = sent[path]
    return files


def _needed(standards: list[dict], written: list[str]) -> list[str]:
    """The written files a byte-reading standard applies to."""
    return judge.dry_run_targets(standards, written)


async def _commit_reads(
    nats_client: Any,
    evidence: dict[str, Any],
    pin: dict[str, Any],
    unread: list[str],
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """``(read entries, guard folders)`` at the delivery's commit, or ``({},
    None)`` without one. A daemon failure leaves both unread."""
    git = evidence.get("git") if isinstance(evidence.get("git"), dict) else {}
    commit = git.get("commit")
    root = git.get("repository") or evidence.get("workspace_root")
    if not commit or not root:
        return {}, None
    guards = list(pin["guard_hashes"])
    if not unread and not guards:
        return {}, {}
    try:
        reply = await _read_at(nats_client, str(root), str(commit), unread, guards)
    except Exception as exc:  # noqa: BLE001 - Unread: the check is unverifiable.
        logger.warning("Company standards: nothing read at %s: %s", commit, exc)
        return {p: {"status": "unread"} for p in unread}, {}
    read, left = {}, READ_BUDGET
    for entry in reply.get("files") or []:
        if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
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
    folders = {
        f.get("path"): f for f in reply.get("folders") or [] if isinstance(f, dict)
    }
    return read, folders


def _guards(
    pin: dict[str, Any],
    evidence: dict[str, Any],
    folders: dict[str, Any] | None,
    sent: dict[str, str],
) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for spec in schema.guard_specs(pin["standards"]):
        activated = pin["guard_hashes"].get(spec["path"]) or {}
        if folders is None:
            seen = overlay(activated, spec, evidence, sent)
            out[spec["path"]] = guard_state(activated, seen, "writes")
        else:
            folder = folders.get(spec["path"])
            seen = _folder_hashes(folder, spec.get("exclude") or []) if folder else None
            out[spec["path"]] = guard_state(activated, seen, "commit")
    return out


async def _run_commands(
    ctx: Context,
    pin: dict[str, Any],
    obs: judge.Observation,
    record: dict[str, Any],
    why_not: str | None,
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
    if not why_not and box is not None and mode not in ISOLATED:
        why_not = (
            "host_sandbox: a command standard runs only in container or bwrap, "
            f"not {mode or 'host'!r}"
        )
    for standard in commands:
        guards = [g["path"] for g in standard.get("guards") or []]
        states = {(record["guards"].get(g) or {}).get("status") for g in guards}
        if "changed" in states:
            record["not_run"][standard["id"]] = verdict.GUARD_CHANGED
        elif states - {"same"}:
            record["not_run"][standard["id"]] = verdict.GUARD_UNREAD
        elif why_not:
            record["not_run"][standard["id"]] = why_not
        else:
            run, _output = await delivery_commands.run_in_folder(
                ctx,
                RUN_KIND,
                standard.get("folder"),
                standard["command"],
                box,
                unavailable,
            )
            record["runs"][standard["id"]] = {**run, "standard": standard["id"]}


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
    except Exception as exc:  # noqa: BLE001 - Unknown pin: nothing recorded, the catalogue judges.
        logger.warning(
            "Company standards pin unavailable for item=%s: %s", item_id, exc
        )
        return
    if pin is None:
        return
    record: dict[str, Any] = {
        k: pin[k] for k in ("set_id", "version", "sha256", "source_commit", "pin")
    }
    record.update(read={}, guards={}, runs={}, not_run={})
    evidence[verdict.EVIDENCE_KEY] = record
    written = [
        w["path"]
        for w in evidence.get("workspace_writes") or []
        if isinstance(w, dict)
        and w.get("status") == "written"
        and isinstance(w.get("path"), str)
    ]
    texts = verdict.confirmed_texts(evidence, targets)
    unread = [p for p in _needed(pin["standards"], written) if p not in texts]
    sent = {
        t["path"]: _sha(t["content"].encode("utf-8"))
        for t in targets
        if isinstance(t.get("content"), str) and "edits" not in t
    }
    read, folders = await _commit_reads(nats_client, evidence, pin, unread)
    record["read"] = read
    record["commit"] = (
        (evidence.get("git") or {}).get("commit") if folders is not None else None
    )
    record["guards"] = _guards(pin, evidence, folders, sent)
    obs = judge.Observation(written=written, declared=[t["path"] for t in targets])
    why_not = None
    if not settings.DELIVERY_TESTS_ENABLED:
        why_not = "the delivery tests are off (DELIVERY_TESTS_ENABLED)"
    elif written_outcome != "pass":
        why_not = "the delivery's files were not written as sent"
    ctx = Context(nats_client, sprint, evidence, engine)
    await _run_commands(ctx, pin, obs, record, why_not)
