"""The control matrix of a pack (issue #697): the factory's general controls and what evidences each.

The first of the ten audit-ready documents (``audit_refs``). Each row is one
control La Fabrique operates on a project, in our own words: its area
(change management, segregation of duties, access, logging, development and
testing, problem handling), its owner (a role, never a name), whether the
platform checks it on its own or a person performs it and the platform
records it, the PCI DSS v4.0.1 requirements it bears on (numbers only), and
its status computed from this project's records:

- ``evidenced``: the records show the control operating, with no exception;
- ``exceptions``: the records show it operating with exceptions, counted;
- ``no record``: nothing in this project's records evidences it yet;
- ``person``: performed outside the factory; only a person can state it.

A control is ``(id, area, owner, how, pci, function)``; its statement is the
text ``audit.control.<id>``. The function takes the snapshot, the document's
``Sources`` and the translator and returns ``(status, observed, marks)``, the
same shape as a check of ``checks.py``. The catalogue is data, so the COBIT
matrix (#695) can map its ids. No model writes any cell; what an agent said
is never read. Controls performed outside the factory (backups, incident
response, continuity) are a person's section.

LG-1 shows the chain's status and keyed mode as verified at compile time
(``audit_chain_observed``, never an input: the pack's own compile appends a
row); what makes the matrix stale is a break, a key or a failing anchor
(``audit_chain``).

Pure; no I/O.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from typing import Any

from services.planning import wstg_plan
from services.planning.project_docs import (
    audit_refs,
    closure,
    collect_access,
    collect_audit,
    domain_checks,
    statements,
    wstg_status,
)
from services.planning.project_docs.audit_refs import row_ref, snapshot_ref
from services.planning.project_docs.control_docs import event_ref
from services.planning.project_docs.layout import build, tr_of
from services.planning.project_docs.log_docs import verification_ref
from services.planning.project_docs.refs import Sources, ref
from services.planning.project_docs.sanitize import md_inline
from services.planning.project_docs.scope_docs import tasks_of
from services.planning.project_docs.transition_docs import integration_ref

EVIDENCED, EXCEPTIONS, NO_RECORD, PERSON = (
    "evidenced",
    "exceptions",
    "no record",
    "person",
)
AUTO, RECORDED = "auto", "recorded"
OUTSIDE = "audit_controls.outside"
Result = tuple[str, str, str]
ControlFn = Callable[[dict[str, Any], Sources, Callable[..., str]], Result]


def _from_check(result: str) -> str:
    return {"met": EVIDENCED, "not met": EXCEPTIONS}.get(result, NO_RECORD)


def approved_first(snapshot: dict, src: Sources, tr) -> Result:
    result, observed, marks = domain_checks.approved_first(snapshot, src, tr)
    return _from_check(result), observed, marks


def verifier_reads(snapshot: dict, src: Sources, tr) -> Result:
    readings = snapshot.get("verifications") or []
    done = [t for _, t in tasks_of(snapshot) if t.get("status") == "done"]
    if not readings and not done:
        return NO_RECORD, tr("audit.c.no_deliveries"), ""
    read = {r.get("task_id") for r in readings}
    unread = [t for t in done if t.get("id") not in read]
    count = Counter(r.get("verdict") for r in readings)
    observed = tr(
        "audit.c.reads_obs",
        readings=len(readings),
        verified=count["verified"],
        refuted=count["refuted"],
        unverifiable=count["unverifiable"],
        unread=len(unread),
    )
    refs = [verification_ref(r, src.lang) for r in readings]
    return (EXCEPTIONS if unread else EVIDENCED), observed, audit_refs.marks(src, refs)


def risk_tiers(snapshot: dict, src: Sources, tr) -> Result:
    readings = snapshot.get("verifications") or []
    if not readings:
        return NO_RECORD, tr("audit.c.no_readings"), ""
    untiered = [r for r in readings if not r.get("tier")]
    high = [r for r in readings if r.get("tier") == "high"]
    holds = [e for e in snapshot.get("events") or [] if e.get("kind") == "risk_hold"]
    observed = tr(
        "audit.c.tiers_obs",
        tiered=len(readings) - len(untiered),
        whole=len(readings),
        high=len(high),
        holds=len(holds),
    )
    refs = [verification_ref(r, src.lang) for r in (untiered or high)]
    refs += [event_ref(e, src.lang) for e in holds]
    return (
        (EXCEPTIONS if untiered else EVIDENCED),
        observed,
        audit_refs.marks(src, refs),
    )


def _releases(snapshot: dict) -> list[dict]:
    return [r for r in snapshot.get("transition") or [] if isinstance(r, dict)]


def release_approved(snapshot: dict, src: Sources, tr) -> Result:
    found = _releases(snapshot)
    if not found:
        return NO_RECORD, tr("audit.c.no_releases"), ""
    approved = [r for r in found if (r.get("review") or {}).get("event") == "approve"]
    observed = tr("audit.c.approved_obs", part=len(approved), whole=len(found))
    refs = [integration_ref(r, tr) for r in found]
    status = EVIDENCED if len(approved) == len(found) else EXCEPTIONS
    return status, observed, audit_refs.marks(src, refs)


def suite_passed(release: dict) -> bool:
    suite = release.get("suite") or {}
    return suite.get("exit_code") == 0 and not suite.get("timed_out")


def release_tested(snapshot: dict, src: Sources, tr) -> Result:
    found = _releases(snapshot)
    if not found:
        return NO_RECORD, tr("audit.c.no_releases"), ""
    passed = [r for r in found if suite_passed(r)]
    observed = tr("audit.c.suite_obs", part=len(passed), whole=len(found))
    refs = [
        ref(
            "suite",
            r.get("integration_id"),
            sha256=(r.get("suite") or {}).get("sha256"),
            label=tr("transition.label_sprint", sprint=r.get("sprint_id")),
        )
        for r in found
    ]
    status = EVIDENCED if len(passed) == len(found) else EXCEPTIONS
    return status, observed, audit_refs.marks(src, refs)


def separated(snapshot: dict, src: Sources, tr) -> Result:
    found = (snapshot.get(collect_access.SOD) or {}).get("approvals") or []
    policy = (snapshot.get(collect_access.SOD) or {}).get("policy") or {}
    if not found:
        return NO_RECORD, tr("audit.c.no_approvals"), ""
    count = Counter(a.get("status") for a in found)
    observed = tr(
        "audit.c.sod_obs",
        mode=audit_refs.known(tr, "audit.mode", policy.get("mode")),
        separated=count["separated"],
        violation=count["violation"],
        exception=count["exception"],
        other=count["unattributed"] + count["not_a_person"],
    )
    bad = [a for a in found if a.get("status") in ("violation", "exception")]
    refs = [audit_refs.approval_ref(a, tr) for a in bad]
    refs = refs or [snapshot_ref("policy", "sod", policy, tr("audit.label_policy"))]
    return (EXCEPTIONS if bad else EVIDENCED), observed, audit_refs.marks(src, refs)


def access_reviewed(snapshot: dict, src: Sources, tr) -> Result:
    access = snapshot.get(collect_access.ACCESS) or {}
    reviews = access.get("reviews") or []
    if not reviews:
        return (
            NO_RECORD,
            tr("audit.c.no_review", days=access.get("interval_days") or "?"),
            "",
        )
    late = [r for r in reviews if not r.get("on_time")]
    observed = tr(
        "audit.c.reviews_obs",
        count=len(reviews),
        late=len(late),
        last=audit_refs.when(reviews[-1].get("completed_at")),
    )
    refs = [audit_refs.entry_ref("access_review", r) for r in reviews]
    return (EXCEPTIONS if late else EVIDENCED), observed, audit_refs.marks(src, refs)


def tokens_bounded(snapshot: dict, src: Sources, tr) -> Result:
    tokens = (snapshot.get(collect_access.ACCESS) or {}).get("tokens") or []
    active = [t for t in tokens if not t.get("revoked_at")]
    if not active:
        return NO_RECORD, tr("audit.c.no_tokens", revoked=len(tokens)), ""
    endless = [t for t in active if not t.get("expires_at")]
    observed = tr("audit.c.tokens_obs", active=len(active), endless=len(endless))
    refs = [audit_refs.entry_ref("token", t, t.get("role")) for t in endless or active]
    return (EXCEPTIONS if endless else EVIDENCED), observed, audit_refs.marks(src, refs)


def access_logged(snapshot: dict, src: Sources, tr) -> Result:
    access = snapshot.get(collect_access.ACCESS) or {}
    members = access.get("members") or {}
    if not members:
        return NO_RECORD, tr("audit.c.no_members"), ""
    changes = access.get("changes") or []
    observed = tr(
        "audit.c.members_obs",
        members=sum(members.values()),
        changes=len(changes),
    )
    refs = [snapshot_ref("membership", "members", members, tr("label_people"))]
    refs += [row_ref(c, tr) for c in changes]
    return EVIDENCED, observed, audit_refs.marks(src, refs)


def _chain_ref(chain: dict, tr) -> dict:
    return snapshot_ref("chain", "audit", chain, tr("audit.label_chain"))


def chain_intact(snapshot: dict, src: Sources, tr) -> Result:
    chain = snapshot.get(collect_audit.CHAIN) or {}
    seen = snapshot.get(collect_audit.OBSERVED) or {}
    status = "broken" if chain.get("broken") else seen.get("status")
    if status not in ("intact", "broken"):
        return NO_RECORD, tr("audit.c.no_chain"), ""
    observed = tr(
        "audit.c.chain_obs",
        status=audit_refs.known(tr, "audit.chain", status),
        mode=md_inline(seen.get("mode")),
        breaks=len(seen.get("breaks") or []),
    )
    mark = src.cite(_chain_ref(chain, tr))
    return (EVIDENCED if status == "intact" else EXCEPTIONS), observed, mark


def chain_anchored(snapshot: dict, src: Sources, tr) -> Result:
    chain = snapshot.get(collect_audit.CHAIN) or {}
    failures = chain.get("anchor_failures") or []
    kinds = chain.get("verified_kinds") or []
    if not failures and not kinds:
        key = (
            "audit.c.anchoring_on"
            if chain.get("anchoring")
            else "audit.c.anchoring_off"
        )
        return NO_RECORD, tr(key), ""
    observed = tr(
        "audit.c.anchors_obs",
        kinds=", ".join(md_inline(k) for k in kinds) or tr("dash_none"),
        failures=len(failures),
    )
    mark = src.cite(_chain_ref(chain, tr))
    return (EXCEPTIONS if failures else EVIDENCED), observed, mark


def _sdlc(snapshot: dict) -> list[dict]:
    return [e for e in snapshot.get(collect_audit.SDLC) or [] if isinstance(e, dict)]


def _sdlc_ref(entry: dict, lang: str) -> dict:
    return verification_ref(entry, lang)


def tests_by_platform(snapshot: dict, src: Sources, tr) -> Result:
    entries = [e for e in _sdlc(snapshot) if "tests_run" in (e.get("checks") or {})]
    if not entries:
        return NO_RECORD, tr("audit.c.no_test_runs"), ""
    count = Counter(e["checks"]["tests_run"] for e in entries)
    claimed = sum(
        1
        for e in entries
        if (e.get("checks") or {}).get("claimed_tests_evidenced") == "refuted"
    )
    observed = tr(
        "audit.c.tests_obs",
        whole=len(entries),
        passed=count["pass"],
        failed=count["refuted"],
        not_run=count["unverifiable"],
        claimed=claimed,
    )
    refs = [_sdlc_ref(e, src.lang) for e in entries]
    status = EXCEPTIONS if count["unverifiable"] else EVIDENCED
    return status, observed, audit_refs.marks(src, refs)


SCANS = ("secops.dependencies", "secops.secrets", "secops.sast")


def scanned(snapshot: dict, src: Sources, tr) -> Result:
    entries = [e for e in _sdlc(snapshot) if set(e.get("checks") or {}) & set(SCANS)]
    if not entries:
        return NO_RECORD, tr("audit.c.no_scans"), ""
    parts = []
    for scan in SCANS:
        ran = [e for e in entries if scan in e["checks"]]
        found = sum(1 for e in ran if e["checks"][scan] != "pass")
        parts.append(
            tr(
                "audit.c.scan_part",
                scan=tr(f"audit.scan.{scan}"),
                ran=len(ran),
                found=found,
            )
        )
    refs = [_sdlc_ref(e, src.lang) for e in entries]
    return EVIDENCED, "; ".join(parts), audit_refs.marks(src, refs)


def security_tested(snapshot: dict, src: Sources, tr) -> Result:
    rows = wstg_status.rows(snapshot, wstg_plan.plan(snapshot))
    applicable = [r for r in rows if r.get("applicable")]
    if not applicable:
        return NO_RECORD, tr("audit.c.no_wstg"), ""
    count = wstg_status.counts(rows)
    observed = tr(
        "audit.c.wstg_obs",
        applicable=len(applicable),
        passed=count[wstg_status.OBSERVED_PASS],
        failed=count[wstg_status.OBSERVED_FAIL],
        not_run=count[wstg_status.NOT_RUN],
        manual=count[wstg_status.NEEDS_MANUAL],
    )
    refs = [
        ref("verification", o.get("verification_id"), sha256=o.get("artifact_sha256"))
        for o in snapshot.get("wstg_observations") or []
    ]
    gaps = count[wstg_status.NOT_RUN] + count[wstg_status.NEEDS_MANUAL]
    return (EXCEPTIONS if gaps else EVIDENCED), observed, audit_refs.marks(src, refs)


def holds_settled(snapshot: dict, src: Sources, tr) -> Result:
    holds = [
        e for e in snapshot.get("events") or [] if e.get("kind") in closure.HOLD_KINDS
    ]
    if not holds:
        return NO_RECORD, tr("audit.c.no_holds"), ""
    left = closure.open_holds(snapshot)
    observed = tr("audit.c.holds_obs", holds=len(holds), open=len(left))
    refs = [event_ref(h["event"], src.lang) for h in left] or [
        event_ref(e, src.lang) for e in holds
    ]
    return (EXCEPTIONS if left else EVIDENCED), observed, audit_refs.marks(src, refs)


# (id, area, owner, how, PCI DSS v4.0.1 numbers, function)
CONTROLS: list[tuple[str, str, str, str, str, ControlFn]] = [
    ("CM-1", "change", "Manager", AUTO, "6.5.1", approved_first),
    ("CM-2", "change", "Verifier", AUTO, "6.5.1", verifier_reads),
    ("CM-3", "change", "Verifier", AUTO, "6.5.1", risk_tiers),
    ("CM-4", "change", "Manager", RECORDED, "6.5.1", release_approved),
    ("CM-5", "change", "daemon", AUTO, "6.5.1", release_tested),
    ("SD-1", "sod", "Owner", AUTO, "6.5.4", separated),
    ("AC-1", "access", "Owner", RECORDED, "7.2.4", access_reviewed),
    ("AC-2", "access", "Owner", AUTO, "7.2.5, 8.6", tokens_bounded),
    ("AC-3", "access", "Owner", AUTO, "7", access_logged),
    ("LG-1", "logging", "platform", AUTO, "10.2, 10.3", chain_intact),
    ("LG-2", "logging", "Owner", AUTO, "10.5", chain_anchored),
    ("DV-1", "development", "Verifier", AUTO, "6.2", tests_by_platform),
    ("DV-2", "development", "Verifier", AUTO, "6.2, 6.3.2", scanned),
    ("DV-3", "development", "QA", RECORDED, "11", security_tested),
    ("PB-1", "problem", "Manager", RECORDED, "12", holds_settled),
]
INPUTS = (
    "specification",
    "architecture",
    "stack",
    "sprints",
    "history",
    "events",
    "carries",
    "verifications",
    "wstg_observations",
    "wstg_reviews",
    "transition",
    collect_access.ACCESS,
    collect_access.SOD,
    collect_audit.CHAIN,
    collect_audit.SDLC,
    statements.key_of("audit_controls"),
)


def run(snapshot: dict[str, Any], src: Sources | None = None) -> list[dict[str, Any]]:
    """Every control's row, in catalogue order, as plain data."""
    lang, tr = tr_of(snapshot)
    src = src or Sources(lang)
    out = []
    for ident, area, owner, how, pci, fn in CONTROLS:
        status, observed, marks = fn(snapshot, src, tr)
        out.append(
            {
                "id": ident,
                "area": area,
                "owner": owner,
                "how": how,
                "pci": pci,
                "status": status,
                "observed": observed,
                "marks": marks,
            }
        )
    return out


def document(snapshot: dict[str, Any]) -> dict[str, Any]:
    """The control matrix from *snapshot*."""
    lang, tr = tr_of(snapshot)
    src = Sources(lang)
    rows = run(snapshot, src)
    body = [tr("audit.controls.intro"), "", tr("audit.controls.header")]
    body.append("|---|---|---|---|---|---|---|---|---|")
    for r in rows:
        body.append(
            f"| {r['id']} | {tr('audit.area.' + r['area'])} | "
            f"{tr('audit.control.' + r['id'])} | {audit_refs.known(tr, 'audit.owner', r['owner'])} | "
            f"{tr('audit.how.' + r['how'])} | {r['pci']} | "
            f"{tr('audit.status.' + r['status'])} | {md_inline(r['observed'], 400)} | "
            f"{r['marks'] or '-'} |"
        )
    count = Counter(r["status"] for r in rows)
    body += [
        "",
        tr(
            "audit.controls.summary",
            evidenced=count[EVIDENCED],
            exceptions=count[EXCEPTIONS],
            none=count[NO_RECORD],
        ),
        "",
        tr("audit.controls.statuses"),
    ]
    heading = tr(statements.SECTIONS[OUTSIDE][1])
    body += ["", f"## {heading}", ""]
    body += statements.lines(snapshot, OUTSIDE, src)
    missing = [
        f"{r['id']} {tr('audit.control.' + r['id'])}"
        for r in rows
        if r["status"] == NO_RECORD
    ]
    return build(
        "audit_controls",
        audit_refs.framework(tr, "6, 7, 8, 10, 11, 12"),
        body,
        src,
        snapshot,
        INPUTS,
        missing,
        persons=[heading],
        statements=statements.filled(snapshot, "audit_controls"),
        data={
            "controls": [
                {"id": r["id"], "area": r["area"], "status": r["status"]} for r in rows
            ]
        },
    )
