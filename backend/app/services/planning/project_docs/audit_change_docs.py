"""The change management evidence report and the test evidence index of a pack (issue #697).

Two of the ten audit-ready documents (``audit_refs``), over the release
records the ITIL transition set already reads (``collect_transition``):

- **Change management evidence report** (``audit_changes.md``; PCI DSS
  6.5.1): every change in the period (a task a release delivered), its count
  tied to the audit chain's sequence numbers, and per change the
  requirements it covers, the Verifier's risk tier and verdict with the run's
  artifact digest, the role that produced it, who approved the release (a
  company role) and when, how it left the factory and whether it was undone.
  The exceptions follow apart: a release with no person's approval, an
  approver who requested the work (the segregation-of-duties records), a
  delivery released over a refuted or unverifiable reading, a release whose
  suite did not pass. The factory records no emergency change path; the
  report says so.
- **Test evidence index and release sign-off** (``audit_tests.md``): each
  acceptance criterion, the tasks that cover it, the tests the Verifier ran
  on their delivery and its verdict, the suite the daemon ran on the release
  and the person's approval of the release, each with its record.

Nothing here reads a review's words or an agent's report of its own tests:
the test outcome is the Verifier's (``tests_run``), the suite result the
daemon's.

Pure; no I/O.
"""

from __future__ import annotations

from typing import Any

from services.planning.project_docs import (
    audit_controls,
    audit_refs,
    collect_access,
    collect_audit,
    specs,
    texts,
    transition,
)
from services.planning.project_docs.audit_refs import by, short, when
from services.planning.project_docs.control_docs import cell
from services.planning.project_docs.layout import build, missing_line, tr_of
from services.planning.project_docs.log_docs import (
    latest_verification,
    verification_ref,
)
from services.planning.project_docs.refs import Sources, ref
from services.planning.project_docs.sanitize import md_id
from services.planning.project_docs.scope_docs import (
    covering,
    requirement_ref,
    spec_ref,
    task_ref,
    tasks_of,
)
from services.planning.project_docs.transition_docs import integration_ref

CHANGE_INPUTS = ("sprints", "transition", collect_audit.SEQ, collect_access.SOD)
TEST_INPUTS = (
    "specification",
    "sprints",
    "verifications",
    "transition",
    collect_audit.SDLC,
)
RELEASE_KINDS = ("sprint_integration_review", "sprint_integration")
MAX_TASKS = 5


def _task_ref(task: dict, release: dict, tr) -> dict:
    return ref(
        "task",
        task.get("task_id"),
        sha256=task.get("sha256"),
        label=tr(
            "transition.label_integration", id=md_id(release.get("integration_id"))
        ),
    )


def _review_ref(review: dict, tr) -> dict:
    return ref(
        "review",
        review.get("id"),
        sha256=review.get("chain_hash") or review.get("sha256"),
        label=audit_refs.known(tr, "transition.event", review.get("event")),
    )


def _approval(release: dict, src: Sources, tr) -> str:
    review = release.get("review") or {}
    if review.get("event") != "approve":
        return tr("audit.changes.not_approved")
    return tr(
        "audit.changes.approved",
        by=by(tr, review.get("by")),
        date=when(review.get("recorded_at")),
        mark=src.cite(_review_ref(review, tr)),
    )


def _released(release: dict, src: Sources, tr) -> str:
    refs, commit = [], None
    for pub in release.get("publications") or []:
        commit = commit or pub.get("commit")
        refs.append(
            ref(
                "release",
                release.get("integration_id"),
                sha256=pub.get("chain_hash") or pub.get("sha256"),
            )
        )
    merge = release.get("merge") or {}
    if merge:
        commit = commit or merge.get("after") or merge.get("commit")
        refs.append(
            ref(
                "merge",
                release.get("integration_id"),
                sha256=merge.get("chain_hash") or merge.get("sha256"),
            )
        )
    mark = src.cite(*refs) if refs else ""
    return f"{short(commit)} {when(release.get('released_at'))} {mark}".strip()


def _sequence(snapshot: dict, tr) -> str:
    seqs = sorted(
        s["seq"]
        for s in snapshot.get(collect_audit.SEQ) or []
        if isinstance(s.get("seq"), int)
    )
    if not seqs:
        return tr("audit.changes.no_seq")
    return tr("audit.changes.seq", first=seqs[0], last=seqs[-1], count=len(seqs))


def _exceptions(snapshot, found, src, tr) -> list[str]:
    lang = src.lang
    rows = []
    for release in found:
        name = tr(
            "audit.changes.release",
            sprint=md_id(release.get("sprint_id")),
            id=md_id(release.get("integration_id")),
        )
        if (release.get("review") or {}).get("event") != "approve":
            mark = src.cite(integration_ref(release, tr))
            rows.append(
                (tr("audit.x.no_approval"), name, tr("audit.x.no_approval_obs"), mark)
            )
        if not audit_controls.suite_passed(release):
            suite = release.get("suite") or {}
            observed = tr(
                "audit.x.suite_obs",
                status=texts.status(lang, suite.get("status")),
                exit="?" if suite.get("exit_code") is None else suite.get("exit_code"),
            )
            mark = src.cite(integration_ref(release, tr))
            rows.append((tr("audit.x.suite"), name, observed, mark))
        for item in transition.problem_readings(release):
            if item["problem"] not in transition.PROBLEM_VERDICTS:
                continue  # high risk alone is no failed check: the tier is in the table
            reading = item["reading"]
            rows.append(
                (
                    tr("audit.x.overridden"),
                    f"T-{md_id(reading.get('task_id'))}, {name}",
                    tr(
                        "audit.x.overridden_obs",
                        verdict=texts.status(lang, reading.get("verdict")),
                        tier=texts.status(lang, reading.get("tier") or "-"),
                    ),
                    src.cite(verification_ref(reading, lang)),
                )
            )
    ids = {r.get("integration_id") for r in found}
    for approval in (snapshot.get(collect_access.SOD) or {}).get("approvals") or []:
        if (
            approval.get("subject_kind") not in RELEASE_KINDS
            or approval.get("subject_id") not in ids
        ):
            continue
        if approval.get("status") not in ("violation", "exception"):
            continue
        rows.append(
            (
                tr("audit.x.same_person"),
                tr("audit.changes.integration", id=md_id(approval.get("subject_id"))),
                tr(
                    "audit.x.same_person_obs",
                    status=tr(f"audit.sod.{approval['status']}"),
                    by=by(tr, approval.get("by")),
                ),
                src.cite(audit_refs.approval_ref(approval, tr)),
            )
        )
    body = [
        tr("audit.changes.exceptions_heading"),
        "",
        tr("audit.changes.exceptions_note"),
        "",
    ]
    if rows:
        body += [tr("audit.changes.exceptions_header"), "|---|---|---|---|"]
        body += [f"| {a} | {b} | {c} | {d} |" for a, b, c, d in rows]
    else:
        body.append(tr("audit.changes.no_exceptions"))
    return body + ["", missing_line(lang, tr("audit.changes.no_emergency"))]


def changes(snapshot: dict[str, Any]) -> dict[str, Any]:
    """The change management evidence report from *snapshot*."""
    lang, tr = tr_of(snapshot)
    src, missing = Sources(lang), [tr("audit.changes.emergency_section")]
    found = transition.releases(snapshot)
    producer = {t.get("id"): t.get("assignee") for _, t in tasks_of(snapshot)}
    body = [tr("audit.changes.intro"), ""]
    if not found:
        body.append(missing_line(lang, tr("audit.changes.no_releases")))
        missing.insert(0, tr("audit.changes.section"))
        return build(
            "audit_changes",
            audit_refs.framework(tr, "6.5.1"),
            body,
            src,
            snapshot,
            CHANGE_INPUTS,
            missing,
        )
    shipped = [(r, t) for r in found for t in transition.delivered(r)]
    body += [
        tr(
            "audit.changes.period",
            changes=len(shipped),
            releases=len(found),
            first=when(found[0].get("released_at")),
            last=when(found[-1].get("released_at")),
            sequence=_sequence(snapshot, tr),
        ),
        "",
        tr("audit.changes.header"),
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for release, task in shipped:
        reading = next(
            (
                r
                for r in release.get("readings") or []
                if r.get("task_id") == task.get("task_id")
            ),
            None,
        )
        undone = next(
            (
                u
                for u in release.get("undone") or []
                if u.get("task_id") == task.get("task_id")
            ),
            None,
        )
        verdict = (
            f"{texts.status(lang, reading.get('verdict'))} {src.cite(verification_ref(reading, lang))}"
            if reading
            else tr("audit.changes.no_reading")
        )
        body.append(
            f"| T-{md_id(task.get('task_id'))} {cell(task.get('title'), 60)} | "
            f"{', '.join(md_id(c) for c in task.get('covers') or []) or '-'} | "
            f"{texts.status(lang, (reading or {}).get('tier') or '-')} | "
            f"{cell(producer.get(task.get('task_id')), 40)} | {verdict} | "
            f"{_approval(release, src, tr)} | {_released(release, src, tr)} | "
            f"{when(undone.get('at')) if undone else '-'} | {src.cite(_task_ref(task, release, tr))} |"
        )
    body += [""] + _exceptions(snapshot, found, src, tr)
    return build(
        "audit_changes",
        audit_refs.framework(tr, "6.5.1"),
        body,
        src,
        snapshot,
        CHANGE_INPUTS,
        missing,
    )


# --- the test evidence index -----------------------------------------------------


def _release_of(snapshot: dict) -> dict[Any, dict]:
    out: dict[Any, dict] = {}
    for release in transition.releases(snapshot):
        for task in transition.delivered(release):
            out[task.get("task_id")] = release
    return out


def _tests(entry: dict | None, tr) -> str:
    outcome = ((entry or {}).get("checks") or {}).get("tests_run")
    return (
        audit_refs.known(tr, "audit.outcome", outcome)
        if outcome
        else tr("audit.tests.no_run")
    )


def _suite(release: dict | None, src: Sources, tr) -> str:
    if not release:
        return tr("audit.tests.not_released")
    suite = release.get("suite") or {}
    mark = src.cite(
        ref("suite", release.get("integration_id"), sha256=suite.get("sha256"))
    )
    key = (
        "audit.tests.suite_passed"
        if audit_controls.suite_passed(release)
        else "audit.tests.suite_failed"
    )
    return f"{tr(key, exit='?' if suite.get('exit_code') is None else suite.get('exit_code'), commit=short(suite.get('tested_commit')))} {mark}"


def _criteria(req: dict) -> list[tuple[str, str]]:
    found = [
        (str(c.get("id")), str(req.get("id")))
        for c in req.get("criteria") or []
        if isinstance(c, dict)
    ]
    return found or [(str(req.get("id")), str(req.get("id")))]


def _index_of(snapshot, spec, src, tr, rows: list) -> list[str]:
    lang = src.lang
    readings, released = latest_verification(snapshot), _release_of(snapshot)
    sdlc = {e.get("verification_id"): e for e in snapshot.get(collect_audit.SDLC) or []}
    body = [tr("audit.tests.header"), "|---|---|---|---|---|---|---|"]
    for req in spec.get("requirements") or []:
        pairs = covering(snapshot, str(req.get("id")), spec)
        for criterion, req_id in _criteria(req):
            tasks = [
                (s, t)
                for s, t in pairs
                if criterion in (t.get("covers") or [])
                or req_id in (t.get("covers") or [])
            ]
            req_mark = src.cite(requirement_ref(spec, req, lang))
            if not tasks:
                body.append(
                    f"| {md_id(criterion)} | {tr('audit.tests.no_task')} | - | - | - | - | {req_mark} |"
                )
                rows.append({"criterion": criterion, "tasks": []})
                continue
            for sprint, task in tasks[:MAX_TASKS]:
                reading = readings.get(task.get("id"))
                release = released.get(task.get("id"))
                marks = [req_mark, src.cite(task_ref(task, sprint.get("id"), lang))]
                if reading:
                    marks.append(src.cite(verification_ref(reading, lang)))
                signed = (
                    _approval(release, src, tr)
                    if release
                    else tr("audit.tests.not_released")
                )
                body.append(
                    f"| {md_id(criterion)} | T-{md_id(task.get('id'))} {texts.status(lang, task.get('status'))} | "
                    f"{_tests(sdlc.get((reading or {}).get('verification_id')), tr)} | "
                    f"{texts.status(lang, reading.get('verdict')) if reading else tr('audit.changes.no_reading')} | "
                    f"{_suite(release, src, tr)} | {signed} | {' '.join(marks)} |"
                )
            rows.append(
                {"criterion": criterion, "tasks": [t.get("id") for _, t in tasks]}
            )
    return body


def tests(snapshot: dict[str, Any]) -> dict[str, Any]:
    """The test evidence index and release sign-off from *snapshot*."""
    lang, tr = tr_of(snapshot)
    src, missing, rows = Sources(lang), [], []
    listed = specs.documented(snapshot)
    body = [tr("audit.tests.intro"), ""]
    if not listed:
        body.append(missing_line(lang, tr("no_spec")))
        missing.append(tr("section.all"))
    for spec in listed:
        body += [specs.heading(spec, src.cite(spec_ref(spec, lang)), lang), ""]
        body += _index_of(snapshot, spec, src, tr, rows) + [""]
    body += [tr("audit.tests.signoff_heading"), "", tr("audit.tests.signoff_note"), ""]
    found = transition.releases(snapshot)
    for release in found:
        name = tr(
            "audit.changes.release",
            sprint=md_id(release.get("sprint_id")),
            id=md_id(release.get("integration_id")),
        )
        body.append(
            f"- {name}: {_approval(release, src, tr)}; {_suite(release, src, tr)}"
        )
    if not found:
        body.append(missing_line(lang, tr("audit.changes.no_releases")))
        missing.append(tr("audit.tests.signoff_section"))
    inputs = specs.inputs(snapshot, TEST_INPUTS)
    return build(
        "audit_tests",
        audit_refs.framework(tr),
        body,
        src,
        snapshot,
        inputs,
        missing,
        data={"tests": rows},
    )
