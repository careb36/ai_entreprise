"""The ``standards`` step: La Fabrique imports its own company standards (issue #700, slice 7).

``.fabrique/standards.toml`` in this repository is La Fabrique's own set
(``docs/archive/design/COMPANY_STANDARDS.md`` §9, adapted to the repository
as its header says). The snapshot carries it like any tracked file, so it is
at the head of the snapshot's default branch, the only place the product
reads it from. The step:

1. reads the file from the snapshot (``snapshot.Local``, or the daemon's
   reader in an owner action) and hashes it here, only to find a version the
   company already holds: the product hashes what the daemon gave it, and
   that stored hash is the record (POSITIONING rule 6). The two agreeing is
   reported (``sha256_matches_snapshot``), as a check of the platform from
   outside, never as its evidence;
2. finds a version of the company with that hash, waiting (``draft``) or in
   force (``active``), so a second run imports nothing; otherwise asks the
   product to import (``POST /v1/companies/{id}/standards/import``, a
   Manager's or an Owner's API token): the daemon reads the file and every
   guard at the default branch's head, the backend validates, hashes and
   dry-runs them, and stores a draft. A 409 (no daemon, no file at the head)
   is reported under ``import_refused`` and the run goes on: company
   standards only add checks, and the every-delivery commands keep running;
3. reports the draft's refusals and ``fails_on_source`` (``ready`` when both
   are empty), the sandbox the daemon reported (``command`` standards are
   activated only on ``container`` or ``bwrap``, decision 4), and, for each
   every-delivery command the company still names, the standard that
   replaces it in this version and in the set in force
   (``company_standards_drafts.replaces_every_delivery``, the loop's own
   rule).

It never activates anything. Putting the set in force is a signed-in Owner's
act on the Procedures page, by an Owner who did not import it (four-eyes,
decision 8); the harness's token cannot (``change_standards`` is in
``ALWAYS_ESCALATE``). Once it is in force, each new task pins it and the
loop runs ``LF-ARCH-1``, ``LF-ARCH-2`` and ``LF-SIZE-1`` instead of the three
every-delivery commands (``every_delivery_retired`` on the delivery's
evidence). The stack profile keeps naming them until ``every_delivery`` is
removed: a task pinned before the activation, or to no set, still runs them
(fail closed: OWASP ASVS 4.0.3 V1.4; no control removed before its
replacement is in force, ISO/IEC 27001:2022 A.8.32).
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path
from typing import Any

PATH = ".fabrique/standards.toml"
BACKEND_APP = Path(__file__).resolve().parents[2] / "backend" / "app"
WAITING_OR_IN_FORCE = ("draft", "active")
ACTIVATE = "a signed-in Owner who did not import it, on the Procedures page"


def drafts():
    """The product's ``company_standards_drafts`` (pure; ``services.contracts``)."""
    if str(BACKEND_APP) not in sys.path:
        sys.path.insert(0, str(BACKEND_APP))
    from services.contracts import company_standards_drafts as module

    return module


def snapshot_sha256(text: str) -> str:
    """The sha256 of the file as the snapshot holds it, computed here."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def replacements(
    commands: list[dict[str, Any]], standards: list[dict[str, Any]]
) -> list[str | None]:
    """For each every-delivery command, the id of the standard in *standards*
    that replaces it (same command and folder, blocking, every delivery), or
    ``None``."""
    rule = drafts().replaces_every_delivery
    return [
        next((s.get("id") for s in standards if rule(s, entry)), None)
        for entry in commands
    ]


def _found(versions: list[dict[str, Any]], sha256: str) -> dict[str, Any] | None:
    return next(
        (
            v
            for v in versions
            if v.get("sha256") == sha256
            and v.get("status") in WAITING_OR_IN_FORCE
            and v.get("source_path") == PATH
        ),
        None,
    )


def step_standards(api, args, state, report, *, snapshot, api_error) -> None:
    """The step (module docstring). *snapshot* reads the snapshot's files;
    *api_error* is the harness's ``ApiError``."""
    cid = state["company_id"]
    out: dict[str, Any] = {"path": PATH}
    report["standards"] = out
    text = snapshot.read(PATH)
    if text is None:
        out["file"] = "missing"
        return
    local = snapshot_sha256(text)
    base = f"/v1/companies/{cid}/standards"
    found = _found(api.get(f"{base}/versions")["versions"], local)
    out["imported"] = found is None
    if found is None:
        try:
            row = api.post(f"{base}/import")
        except api_error as exc:
            if getattr(exc, "status", None) != 409:
                raise
            out["import_refused"] = str(exc)[:500]
            return
    else:
        row = api.get(f"{base}/versions/{found['version']}")
    state["standards_version"] = row["version"]
    view = api.get(base)
    in_force = view.get("in_force") or {}
    commands = (view.get("every_delivery") or {}).get("commands") or []
    standards = row.get("standards") or []
    refusals = [r.get("code") for r in row.get("refusals") or []]
    fails = list(row.get("fails_on_source") or [])
    out.update(
        version=row["version"],
        status=row["status"],
        sha256=row["sha256"],
        sha256_matches_snapshot=row["sha256"] == local,
        source_commit=row.get("source_commit"),
        source_base=row.get("source_base"),
        standards=[s.get("id") for s in standards],
        kinds=sorted({str(s.get("kind")) for s in standards}),
        refusals=refusals,
        fails_on_source=fails,
        not_run=list((row.get("dry_run") or {}).get("not_run") or []),
        sandbox_seen=row.get("sandbox_seen"),
        ready=not refusals and not fails,
        in_force_version=in_force.get("version"),
        awaiting_owner=row["status"] == "draft",
        activate_by=ACTIVATE if row["status"] == "draft" else None,
    )
    this_version = replacements(commands, standards)
    in_force_now = replacements(commands, in_force.get("standards") or [])
    out["every_delivery"] = [
        {
            "command": entry.get("command"),
            "folder": entry.get("folder"),
            "replaced_by": mine,
            "replaced_in_force_by": now,
        }
        for entry, mine, now in zip(commands, this_version, in_force_now, strict=True)
    ]
    out["replaces_every_delivery"] = bool(commands) and all(this_version)
