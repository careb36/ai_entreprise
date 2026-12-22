"""A person accepts a conflict resolution the daemon held (issue #781, point 5).

DevOps may name a line its resolution drops, with a reason. When every lost
line was named and every other check held, the daemon commits nothing and the
attempt is ``needs_person`` (``conflict_resolution``): dropping either side's
work is a person's decision. The sprint page shows the proposal (a claim)
beside the daemon's checks (observations); this lets a Manager accept it in
one step instead of resolving by hand.

- **What is accepted is what was shown.** The proposal is resent as the note
  kept it (each region's text and the named drops; a note whose texts were
  not kept whole cannot be accepted), with the lines the daemon observed
  dropped. The daemon starts the merge again, runs every check, and commits
  only when the lines it drops now are exactly those, per file
  (``workspace.git.resolve``'s ``accept``). A branch that moved since is
  refused, and nothing is written.
- **Only the conflict waiting now.** The note must be on the sprint's latest
  integration, which must still stop at a conflict on the same task branch;
  the sprint's integration lock is held throughout, so no integration runs
  meanwhile.
- **Segregation of duties.** Accepting is the release of work the risk tier
  held, so ``sod.enforce`` holds it to the rule as ``sod.ACCEPT_HELD`` with
  the sprint's starter as requester: the person who started the sprint does
  not accept its resolution (403, audited ``sod_refused``) unless the
  company's mode, its single-person exception or an emergency reason says
  otherwise (issue #831).
- **Recorded apart.** The note keeps DevOps's attempt as it was
  (``needs_person``: it was not resolved without a person, and the conflict
  metrics count it so) and gains ``accepted``: who, when, the rule's outcome
  and the daemon's report of the new attempt (``observed``), kept apart from
  the claim. Each acceptance, committed or not, is audited
  ``conflict_resolution_accepted`` or ``conflict_resolution_accept_failed``.
  After a commit the integration runs again (the caller does it, still under
  the lock), so the suite, the type check and the lint judge the result; a
  person still merges or publishes it.
- **Or edited first** (``resolution_edit``): the person may amend DevOps's
  region texts and name the lines the edit drops. The edit is the person's
  claim, kept on ``accepted`` as ``edit`` with the platform's hash; the daemon
  checks it from the start like DevOps's (``accept.edited``) and commits only
  when it drops exactly the lines the person named. The audit entry names
  the person as editor and acceptor.

Reference: GitHub's conflict editor (the person sees each side and commits the
resolution as themself) and the four-eyes release of ``sod`` (ISO/IEC
27001:2022 A.5.3). Design only, no code.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from models.integration import SprintIntegration
from models.sprint import Sprint
from off_loop import on_loop
from sqlmodel import Session, select

from services.loop import sod_requesters
from services.platform import sod
from services.platform.agent_service import AgentService
from services.release import conflict_resolution, resolution_edit
from services.workspace import workspace_daemon

ACCEPTED = "conflict_resolution_accepted"
NOT_COMMITTED = "conflict_resolution_accept_failed"


class AcceptRefused(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status, self.detail = status, detail


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def proposal_of(note: dict[str, Any]) -> list[dict[str, Any]] | None:
    """The files to resend, from the note's claim; ``None`` when it was not kept whole."""
    claim = note.get("claim")
    if not isinstance(claim, dict) or claim.get("truncated"):
        return None
    drops: dict[str, list[dict[str, str]]] = {}
    for drop in claim.get("drops") or []:
        drops.setdefault(drop.get("path"), []).append(
            {k: drop.get(k) for k in ("side", "line", "reason")}
        )
    files = []
    for entry in claim.get("files") or []:
        regions = entry.get("regions")
        if not isinstance(regions, list) or any(
            not isinstance(t, str) for t in regions
        ):
            return None
        files.append(
            {
                "path": entry.get("path"),
                "regions": regions,
                **(
                    {"drops": drops[entry["path"]]}
                    if entry.get("path") in drops
                    else {}
                ),
            }
        )
    return files or None


def observed_drops(note: dict[str, Any]) -> dict[str, list[dict[str, str]]]:
    """Per file, the lines the daemon observed dropped: what the person accepts."""
    out: dict[str, list[dict[str, str]]] = {}
    for check in (note.get("observed") or {}).get("file_checks") or []:
        lines = [
            {"side": d.get("side"), "line": d.get("line")}
            for d in check.get("dropped") or []
            if isinstance(d, dict)
        ]
        if lines and isinstance(check.get("path"), str):
            out[check["path"]] = lines
    return out


def target(
    session: Session, sprint: Sprint, integration_id: int, index: int
) -> tuple[SprintIntegration, dict[str, Any]]:
    """The integration and the held note a person may accept now, or ``AcceptRefused``."""
    row = session.get(SprintIntegration, integration_id)
    if row is None or row.sprint_id != sprint.id or row.company_id != sprint.company_id:
        raise AcceptRefused(404, "Integration not found")
    notes = (row.details or {}).get("resolutions") or []
    if not 0 <= index < len(notes) or not isinstance(notes[index], dict):
        raise AcceptRefused(404, "Resolution not found")
    note = notes[index]
    if note.get("status") != "needs_person":
        raise AcceptRefused(409, "Only a resolution held for a person can be accepted")
    if (note.get("accepted") or {}).get("status") == "committed":
        raise AcceptRefused(409, "This resolution was already accepted")
    latest = session.exec(
        select(SprintIntegration)
        .where(SprintIntegration.sprint_id == sprint.id)
        .order_by(SprintIntegration.created_at.desc(), SprintIntegration.id.desc())
    ).first()
    conflict_branch = (row.conflict or {}).get("branch")
    if (
        latest is None
        or latest.id != row.id
        or row.status != "conflict"
        or not conflict_branch
        or conflict_branch != note.get("branch")
    ):
        raise AcceptRefused(
            409,
            "The integration moved on: this resolution is no longer for the "
            "conflict it waits on. Integrate again.",
        )
    if proposal_of(note) is None:
        raise AcceptRefused(
            409,
            "The proposal was not kept whole, so it cannot be resent: resolve it by hand.",
        )
    if not observed_drops(note):
        raise AcceptRefused(409, "The daemon observed no dropped line to accept")
    return row, note


def segregate(
    session: Session,
    sprint: Sprint,
    row: SprintIntegration,
    index: int,
    actor: sod.Person | None,
    emergency_reason: str | None,
) -> str:
    """The rule's outcome for *actor* accepting; raises ``AcceptRefused`` (403) when it refuses."""
    try:
        return sod.enforce(
            session,
            sprint.company_id,
            sod.ACCEPT_HELD,
            {
                "kind": "sprint_integration_resolution",
                "id": row.id,
                "sprint_id": sprint.id,
                "attempt": index,
            },
            actor,
            sod_requesters.of_sprint(session, sprint),
            emergency_reason=emergency_reason,
        )
    except sod.SodRefused as refused:
        raise AcceptRefused(refused.status, refused.detail) from refused


def request_of(
    row: SprintIntegration,
    note: dict[str, Any],
    by: str,
    edited: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """The ``workspace.git.resolve`` request that resends the proposal, accepted by *by*.

    With *edited* (``resolution_edit.edited_files``), the person's edit is sent
    instead, and the lines it names as dropped are the ones accepted."""
    if edited is not None:
        resolver = note.get("resolver") or "DevOps"
        return {
            "workspace_root": row.repository,
            "branch": row.branch,
            "merge": note.get("branch"),
            "files": edited,
            "resolver": f"{by}, editing {resolver}'s proposal",
            "accept": {
                "by": by,
                "dropped": resolution_edit.dropped_of(edited),
                "edited": True,
            },
        }
    return {
        "workspace_root": row.repository,
        "branch": row.branch,
        "merge": note.get("branch"),
        "files": proposal_of(note),
        "resolver": note.get("resolver") or "DevOps",
        "accept": {"by": by, "dropped": observed_drops(note)},
    }


def record(
    session: Session,
    row_id: int,
    index: int,
    report: dict[str, Any],
    *,
    by: str,
    by_user_id: int | None,
    sod_outcome: str,
    edit: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Keep the daemon's answer on the note as ``accepted``, audited; the entry kept.

    *edit* is the person's edit (``resolution_edit.record_of``), kept as a claim."""
    row = session.get(SprintIntegration, row_id)
    committed = conflict_resolution.status_of(report) == "committed"
    entry = {
        "status": "committed" if committed else "not_committed",
        "by": by,
        "by_user_id": by_user_id,
        "at": _now().isoformat(),
        "sod": sod_outcome,
        "observed": conflict_resolution.observed_of(report),
        **({"edit": edit} if edit is not None else {}),
    }
    details = dict(row.details or {})
    notes = [dict(n) for n in details.get("resolutions") or []]
    notes[index] = {**notes[index], "accepted": entry}
    details["resolutions"] = notes
    row.details = details
    session.add(row)
    AgentService().audit_interaction(
        session=session,
        company_id=row.company_id,
        interaction_id=f"sprint:{row.sprint_id}:integration",
        agent_id=f"human:{by}",
        action=ACCEPTED if committed else NOT_COMMITTED,
        details={
            "company_id": str(row.company_id),
            "sprint_id": row.sprint_id,
            "integration_id": row.id,
            "attempt": index,
            "branch": notes[index].get("branch"),
            "by_user_id": by_user_id,
            "sod": sod_outcome,
            "accepted_by": by,
            **(
                {"edited_by": edit["by"], "edit_sha256": edit["sha256"]}
                if edit is not None
                else {}
            ),
        },
        result={
            "commit": entry["observed"]["commit"],
            "problems": entry["observed"]["problems"],
        },
        decision_signature=None,
        cost_tokens=0,
    )
    session.commit()
    return entry


def accept(
    nats_client: Any,
    session: Session,
    row: SprintIntegration,
    index: int,
    *,
    by: str,
    by_user_id: int | None,
    sod_outcome: str,
    edited: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Resend the held proposal, or the person's edit of it, with the person's
    acceptance; the ``accepted`` entry kept.

    Raises ``workspace_daemon.DaemonUnavailable`` or ``DaemonError`` when the
    daemon could not answer; nothing is recorded then."""
    note = (row.details or {})["resolutions"][index]
    locks, timeout = conflict_resolution.lock_files_part(
        session, row.company_id, row.conflict
    )
    report = on_loop(
        workspace_daemon.daemon_request,
        nats_client,
        "workspace.git.resolve",
        request_of(row, note, by, edited) | locks,
        timeout,
    )
    return record(
        session,
        row.id,
        index,
        report,
        by=by,
        by_user_id=by_user_id,
        sod_outcome=sod_outcome,
        edit=resolution_edit.record_of(edited, by) if edited is not None else None,
    )


__all__ = [
    "ACCEPTED",
    "NOT_COMMITTED",
    "AcceptRefused",
    "accept",
    "observed_drops",
    "proposal_of",
    "record",
    "request_of",
    "segregate",
    "target",
]
