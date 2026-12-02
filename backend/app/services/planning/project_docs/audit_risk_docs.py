"""The findings register and the risk assessment of a pack (issue #697).

Two of the ten audit-ready documents (``audit_refs``):

- **Findings register** (``audit_findings.md``): every hold, escalation,
  refuted delivery, failed security test and release whose suite did not
  pass, as a finding with its condition, the criterion it fails (a factory
  rule or the test), its cause, its effect, its status and the retest that
  closed it. The cause the platform observed (the Verifier's failed checks)
  and the cause an agent stated (a block reason) sit in two columns, never
  one: the stated one is quoted as a claim. The recommendation, management
  response, owner and target date are a person's section.
- **Risk assessment** (``audit_risk.md``; PCI DSS 12.3.1): what the records
  observe as input (deliveries by risk tier, holds, high-risk readings left
  open) and two person sections: the project's risks beyond each delivery,
  and the targeted risk analysis for the frequency of each periodic control.

Pure; no I/O.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from services.planning import wstg_plan
from services.planning.project_docs import (
    audit_controls,
    audit_refs,
    closure,
    collect_audit,
    iterations,
    statements,
    texts,
    transition,
    wstg_status,
)
from services.planning.project_docs.control_docs import cell, event_ref, rule_ref
from services.planning.project_docs.layout import build, missing_line, tr_of
from services.planning.project_docs.log_docs import verification_ref
from services.planning.project_docs.refs import Sources, ref
from services.planning.project_docs.sanitize import md_id, md_inline
from services.planning.project_docs.scope_docs import tasks_of
from services.planning.project_docs.transition_docs import integration_ref

RESPONSE = "audit_findings.response"
OPEN, CARRIED, CLOSED = "open", "carried", "closed"
REGISTER, TARGETED = "audit_risk.register", "audit_risk.targeted"
FINDING_INPUTS = (
    "sprints",
    "events",
    "carries",
    "verifications",
    "transition",
    collect_audit.SDLC,
    *wstg_status.INPUTS,
    statements.key_of("audit_findings"),
)
RISK_INPUTS = (
    "sprints",
    "events",
    "carries",
    "verifications",
    statements.key_of("audit_risk"),
)
EVENT_KINDS = ("blocked", "escalated", "risk_hold")
REASON_LIMIT = 240


def _retest(snapshot: dict, task_id: Any, after: str, src: Sources) -> str:
    """The first verified reading of *task_id* after *after*, cited, else ``-``."""
    for reading in snapshot.get("verifications") or []:
        if (
            reading.get("task_id") == task_id
            and reading.get("verdict") == "verified"
            and str(reading.get("observed_at") or "") > after
        ):
            return f"{audit_refs.when(reading.get('observed_at'))} {src.cite(verification_ref(reading, src.lang))}"
    return "-"


def _failed_checks(entry: dict | None, tr) -> str:
    failed = [k for k, v in ((entry or {}).get("checks") or {}).items() if v != "pass"]
    if not failed:
        return "-"
    return tr(
        "audit.f.failed_checks", checks=", ".join(md_inline(k, 40) for k in failed)
    )


def findings(snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    """Every finding as plain data with its cells, in the order recorded (events,
    refuted readings, failed security tests, releases whose suite failed)."""
    lang, tr = tr_of(snapshot)
    src = Sources(lang)
    return _findings(snapshot, src, tr)


def _findings(snapshot: dict, src: Sources, tr) -> list[dict[str, Any]]:
    lang = src.lang
    status_of = {t.get("id"): t.get("status") for _, t in tasks_of(snapshot)}
    still_open = {h["event"].get("id") for h in closure.open_holds(snapshot)}
    carried = {c.get("from_task_id") for c in iterations.carries(snapshot)}

    def settled(task: Any) -> str:
        """A finding no longer open: its task carried by the platform, or closed."""
        moved = task in carried and status_of.get(task) != "done"
        return CARRIED if moved else CLOSED

    sdlc = {e.get("verification_id"): e for e in snapshot.get(collect_audit.SDLC) or []}
    loop = src.cite(rule_ref(audit_refs.LOOP_DOC, tr("audit.f.rule_loop")))
    out: list[dict[str, Any]] = []
    for event in snapshot.get("events") or []:
        kind = event.get("kind")
        if kind not in EVENT_KINDS:
            continue
        task = event.get("task_id")
        stated = event.get("reason")
        out.append(
            {
                "source": kind,
                "condition": tr(
                    f"audit.f.cond.{kind}",
                    task=md_id(task),
                    actor=cell(event.get("actor"), 40),
                ),
                "criteria": f"{tr('audit.f.crit.' + kind)} {loop}",
                "observed": "-",
                "stated": tr(
                    "audit.f.stated",
                    actor=cell(event.get("actor"), 40),
                    text=md_inline(stated, REASON_LIMIT),
                )
                if stated
                else "-",
                "effect": tr(
                    "audit.f.effect_task",
                    status=texts.status(lang, status_of.get(task, "unknown")),
                ),
                "status": OPEN if event.get("id") in still_open else settled(task),
                "retest": _retest(
                    snapshot, task, str(event.get("created_at") or ""), src
                ),
                "marks": src.cite(event_ref(event, lang)),
            }
        )
    for reading in snapshot.get("verifications") or []:
        if reading.get("verdict") != "refuted":
            continue
        task = reading.get("task_id")
        retest = _retest(snapshot, task, str(reading.get("observed_at") or ""), src)
        out.append(
            {
                "source": "refuted",
                "condition": tr(
                    "audit.f.cond.refuted",
                    task=md_id(task),
                    run=md_id(reading.get("run_id")),
                ),
                "criteria": f"{tr('audit.f.crit.refuted')} {loop}",
                "observed": _failed_checks(
                    sdlc.get(reading.get("verification_id")), tr
                ),
                "stated": "-",
                "effect": tr(
                    "audit.f.effect_task",
                    status=texts.status(lang, status_of.get(task, "unknown")),
                ),
                "status": CLOSED
                if retest != "-" or status_of.get(task) == "done"
                else (CARRIED if task in carried else OPEN),
                "retest": retest,
                "marks": src.cite(verification_ref(reading, lang)),
            }
        )
    for row in wstg_status.rows(snapshot, wstg_plan.plan(snapshot)):
        if row.get("status") != wstg_status.OBSERVED_FAIL:
            continue
        ev = row.get("evidence") or {}
        observed = ev.get("kind") == "verification"
        mark = (
            ref(
                "verification",
                ev.get("verification_id"),
                sha256=ev.get("artifact_sha256"),
            )
            if observed
            else ref("review", ev.get("review_id"), sha256=ev.get("record_sha256"))
        )
        note = ev.get("observation") if observed else ev.get("note")
        stated = tr(
            "audit.f.stated",
            actor=cell(ev.get("reviewer_role"), 40),
            text=md_inline(note, REASON_LIMIT),
        )
        out.append(
            {
                "source": "wstg",
                "condition": tr(
                    "audit.f.cond.wstg",
                    test=md_id(row.get("id")),
                    name=md_inline(row.get("name"), 80),
                ),
                "criteria": tr("audit.f.crit.wstg"),
                "observed": md_inline(note, REASON_LIMIT) if observed and note else "-",
                "stated": stated if not observed and note else "-",
                "effect": tr("audit.f.effect_wstg"),
                "status": OPEN,
                "retest": "-",
                "marks": src.cite(mark),
            }
        )
    for release in transition.releases(snapshot):
        if audit_controls.suite_passed(release):
            continue
        suite = release.get("suite") or {}
        out.append(
            {
                "source": "suite",
                "condition": tr(
                    "audit.f.cond.suite",
                    sprint=md_id(release.get("sprint_id")),
                    id=md_id(release.get("integration_id")),
                ),
                "criteria": f"{tr('audit.f.crit.suite')} {loop}",
                "observed": tr(
                    "audit.f.suite_obs",
                    exit="?"
                    if suite.get("exit_code") is None
                    else suite.get("exit_code"),
                    failing="?"
                    if suite.get("failing") is None
                    else suite.get("failing"),
                ),
                "stated": "-",
                "effect": tr("audit.f.effect_suite"),
                "status": OPEN,
                "retest": "-",
                "marks": src.cite(
                    integration_ref(release, tr),
                    ref(
                        "suite",
                        release.get("integration_id"),
                        sha256=suite.get("sha256"),
                    ),
                ),
            }
        )
    for n, item in enumerate(out, 1):
        item["id"] = f"F-{n}"
    return out


def findings_register(snapshot: dict[str, Any]) -> dict[str, Any]:
    """The findings register from *snapshot*."""
    lang, tr = tr_of(snapshot)
    src, missing = Sources(lang), []
    found = _findings(snapshot, src, tr)
    body = [tr("audit.f.intro"), ""]
    if found:
        count = Counter(f["status"] for f in found)
        body += [
            tr(
                "audit.f.counts",
                total=len(found),
                open=count[OPEN],
                carried=count[CARRIED],
                closed=count[CLOSED],
            ),
            "",
        ]
        body += [tr("audit.f.header"), "|---|---|---|---|---|---|---|---|---|"]
        for f in found:
            status = tr(f"audit.f.{f['status']}")
            body.append(
                f"| {f['id']} | {f['condition']} | {f['criteria']} | {f['observed']} | {f['stated']} | "
                f"{f['effect']} | {status} | {f['retest']} | {f['marks']} |"
            )
    else:
        body.append(missing_line(lang, tr("audit.f.none")))
        missing.append(tr("audit.f.section"))
    heading = tr(statements.SECTIONS[RESPONSE][1])
    body += ["", f"## {heading}", "", tr("audit.f.response_note"), ""]
    body += statements.lines(snapshot, RESPONSE, src)
    return build(
        "audit_findings",
        audit_refs.framework(tr),
        body,
        src,
        snapshot,
        FINDING_INPUTS,
        missing,
        persons=[heading],
        statements=statements.filled(snapshot, "audit_findings"),
        data={
            "findings": [
                {"id": f["id"], "source": f["source"], "status": f["status"]}
                for f in found
            ]
        },
    )


def risk_assessment(snapshot: dict[str, Any]) -> dict[str, Any]:
    """The risk assessment from *snapshot*: observed input, then a person's analysis."""
    lang, tr = tr_of(snapshot)
    src, missing = Sources(lang), []
    readings = snapshot.get("verifications") or []
    body = [tr("audit.risk.intro"), "", tr("audit.risk.observed_heading"), ""]
    if readings:
        tiers = Counter(r.get("tier") or "none" for r in readings)
        refs = [verification_ref(r, lang) for r in readings if r.get("tier") == "high"]
        refs = refs or [verification_ref(r, lang) for r in readings]
        body.append(
            tr(
                "audit.risk.tiers",
                high=tiers["high"],
                medium=tiers["medium"],
                low=tiers["low"],
                none=tiers["none"],
                mark=audit_refs.marks(src, refs),
            )
        )
    else:
        body.append(missing_line(lang, tr("audit.c.no_readings")))
        missing.append(tr("audit.risk.section_tiers"))
    holds = closure.open_holds(snapshot)
    risks = closure.open_risks(snapshot)
    held = [e for e in snapshot.get("events") or [] if e.get("kind") == "risk_hold"]
    refs = [event_ref(h["event"], lang) for h in holds] + [
        verification_ref(r, lang) for r in risks
    ]
    body += [
        "",
        tr(
            "audit.risk.open",
            holds=len(held),
            open_holds=len(holds),
            open_risks=len(risks),
            mark=audit_refs.marks(src, refs) or f"({tr('no_source')})",
        ),
        "",
        tr("audit.risk.see_register"),
    ]
    persons = []
    for section in (REGISTER, TARGETED):
        heading = tr(statements.SECTIONS[section][1])
        persons.append(heading)
        body += ["", f"## {heading}", ""] + statements.lines(snapshot, section, src)
    return build(
        "audit_risk",
        audit_refs.framework(tr, "12.3.1"),
        body,
        src,
        snapshot,
        RISK_INPUTS,
        missing,
        persons=persons,
        statements=statements.filled(snapshot, "audit_risk"),
    )
