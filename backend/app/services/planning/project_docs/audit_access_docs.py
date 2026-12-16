"""The segregation-of-duties matrix, the access review and the audit-trail extract (issue #697).

Three of the ten audit-ready documents (``audit_refs``), over the keys
``collect_access`` and ``collect_audit`` read:

- **Segregation-of-duties matrix with violations** (``audit_sod.md``; PCI
  DSS 6.5.4): the company's rule (``services/platform/sod``) and its mode,
  who did each duty (request, plan, deliver, verify, approve, release) by
  agent role or by people's company role, every approval that broke the
  rule (a violation, or the single-person exception) and every refusal the
  platform recorded.
- **Access review** (``audit_access.md``; PCI DSS 7.2.4, 7.2.5, 8.6): the
  members counted by role, the API tokens with their role, expiry and
  revocation, each access review an Owner completed and whether it was on
  time, and the audit rows that granted or removed access; access outside
  the factory and its sign-off are a person's section.
- **Audit-trail extract with chain verification** (``audit_trail.md``; PCI
  DSS 10.2, 10.3, 10.5): the verification of the company's audit chain, its
  anchors outside the factory, the actions it logs and the rows the other
  audit documents cite. The head and the counts, which every new row moves,
  are shown as verified at compile time and are not an input of the drift
  digest.

People are never named: a code says who (``audit_refs.by``).

Pure; no I/O.
"""

from __future__ import annotations

from typing import Any

from services.planning.project_docs import (
    audit_anchor_extract,
    audit_refs,
    collect_access,
    collect_audit,
    statements,
)
from services.planning.project_docs.audit_refs import by, row_ref, snapshot_ref, when
from services.planning.project_docs.layout import build, missing_line, tr_of
from services.planning.project_docs.refs import Sources
from services.planning.project_docs.sanitize import md_id, md_inline

SOD_INPUTS = (collect_access.SOD,)
ACCESS_INPUTS = (collect_access.ACCESS, statements.key_of("audit_access"))
TRAIL_INPUTS = (
    collect_audit.CHAIN,
    collect_audit.SEQ,
    collect_access.ACCESS,
    collect_access.SOD,
)
ACCESS_OUTSIDE = "audit_access.outside"
MAX_ROWS = 50


def _policy_ref(policy: dict, tr) -> dict:
    return snapshot_ref("policy", "sod", policy, tr("audit.label_policy"))


def segregation(snapshot: dict[str, Any]) -> dict[str, Any]:
    """The segregation-of-duties matrix with its violations."""
    lang, tr = tr_of(snapshot)
    src, missing = Sources(lang), []
    found = snapshot.get(collect_access.SOD) or {}
    policy = found.get("policy") or {}
    body = [tr("audit.sod.intro"), ""]
    if policy:
        held = ", ".join(
            audit_refs.known(tr, "audit.action", a) for a in policy.get("held") or []
        )
        body.append(
            tr(
                "audit.sod.policy",
                mode=audit_refs.known(tr, "audit.mode", policy.get("mode")),
                held=held or tr("dash_none"),
                saved=tr("audit.sod.saved")
                if policy.get("saved")
                else tr("audit.sod.default"),
                approvers=policy.get("approvers", 0),
                mark=src.cite(_policy_ref(policy, tr)),
            )
        )
        if policy.get("solo_exception"):
            key = (
                "audit.sod.solo_in_force"
                if policy.get("solo_in_force")
                else "audit.sod.solo_dormant"
            )
            body += ["", tr(key, at=when(policy.get("solo_granted_at")))]
    else:
        body.append(missing_line(lang, tr("audit.sod.no_policy")))
        missing.append(tr("audit.sod.section_policy"))
    body += [
        "",
        tr("audit.sod.rule"),
        "",
        tr("audit.sod.matrix_heading"),
        "",
        tr("audit.sod.matrix_note"),
        "",
    ]
    duties = found.get("duties") or {}
    if duties.get("people") or duties.get("agents"):
        body += [tr("audit.sod.matrix_header"), "|---|---|---|---|---|---|---|---|"]
        for group, rows in (
            ("people", duties.get("people") or {}),
            ("agents", duties.get("agents") or {}),
        ):
            for who, counts in rows.items():
                name = by(tr, who) if group == "people" else md_inline(who, 40)
                body.append(
                    f"| {tr('audit.sod.group_' + group)} | {name} | "
                    + " | ".join(str(counts.get(d, 0)) for d in collect_access.DUTIES)
                    + " |"
                )
        body += [
            "",
            tr(
                "audit.sod.matrix_source",
                mark=src.cite(
                    snapshot_ref("sod", "duties", duties, tr("audit.label_duties"))
                ),
            ),
        ]
    else:
        body.append(missing_line(lang, tr("audit.sod.no_duties")))
        missing.append(tr("audit.sod.section_matrix"))
    approvals = found.get("approvals") or []
    counts = {
        s: sum(1 for a in approvals if a.get("status") == s)
        for s in ("separated", "violation", "exception", "unattributed", "not_a_person")
    }
    body += [
        "",
        tr("audit.sod.violations_heading"),
        "",
        tr("audit.sod.counts", **counts),
        "",
    ]
    broken = [a for a in approvals if a.get("status") in ("violation", "exception")]
    if broken:
        body += [tr("audit.sod.violations_header"), "|---|---|---|---|---|---|"]
        for a in broken[-MAX_ROWS:]:
            body.append(
                f"| {audit_refs.known(tr, 'audit.action', a.get('action'))} | "
                f"{audit_refs.known(tr, 'audit.subject', a.get('subject_kind'))} {md_id(a.get('subject_id'))} | "
                f"{by(tr, a.get('by'))} | {', '.join(audit_refs.known(tr, 'audit.why', w) for w in a.get('conflicts') or [])} | "
                f"{tr('audit.sod.' + a['status'])} | {src.cite(audit_refs.approval_ref(a, tr))} |"
            )
    elif approvals:
        body.append(tr("audit.sod.no_violations"))
    else:
        body.append(missing_line(lang, tr("audit.sod.no_approvals")))
        missing.append(tr("audit.sod.section_approvals"))
    refusals = found.get("refusals") or []
    body += ["", tr("audit.sod.refusals_heading"), ""]
    if refusals:
        body += [tr("audit.sod.refusals_header"), "|---|---|---|---|"]
        for r in refusals[-MAX_ROWS:]:
            body.append(
                f"| {audit_refs.known(tr, 'audit.action', r.get('approval'))} | "
                f"{audit_refs.known(tr, 'audit.subject', r.get('subject_kind'))} {md_id(r.get('subject_id'))} | "
                f"{when(r.get('at'))} | {src.cite(row_ref(r, tr))} |"
            )
    else:
        body.append(tr("audit.sod.no_refusals"))
    return build(
        "audit_sod",
        audit_refs.framework(tr, "6.5.4"),
        body,
        src,
        snapshot,
        SOD_INPUTS,
        missing,
    )


def _tokens(access: dict, src: Sources, tr) -> list[str]:
    tokens = access.get("tokens") or []
    body = [tr("audit.access.tokens_heading"), "", tr("audit.access.tokens_note"), ""]
    if not tokens:
        return body + [tr("audit.access.no_tokens")]
    body += [tr("audit.access.tokens_header"), "|---|---|---|---|---|---|---|"]
    for t in tokens[-MAX_ROWS:]:
        expiry = (
            when(t.get("expires_at"))
            if t.get("expires_at")
            else tr("audit.access.never")
        )
        body.append(
            f"| {md_id(t.get('id'))} | {md_inline(t.get('role'), 20)} | {by(tr, t.get('by'))} | "
            f"{when(t.get('created_at'))} | {expiry} | {when(t.get('revoked_at'))} | "
            f"{src.cite(audit_refs.entry_ref('token', t, t.get('role')))} |"
        )
    return body


def _reviews(access: dict, src: Sources, tr, lang: str, missing: list) -> list[str]:
    reviews = access.get("reviews") or []
    body = [
        tr("audit.access.reviews_heading"),
        "",
        tr(
            "audit.access.reviews_note",
            days=access.get("interval_days") or "?",
            inactive=access.get("inactive_days") or "?",
        ),
        "",
    ]
    if not reviews:
        missing.append(tr("audit.access.section_reviews"))
        return body + [missing_line(lang, tr("audit.access.no_reviews"))]
    body += [tr("audit.access.reviews_header"), "|---|---|---|---|---|---|---|---|"]
    for r in reviews[-MAX_ROWS:]:
        s = r.get("summary") or {}
        marks = [src.cite(audit_refs.entry_ref("access_review", r))]
        if r.get("chain_hash"):
            marks.append(
                src.cite(row_ref({**r, "action": "access_review_completed"}, tr))
            )
        body.append(
            f"| {md_id(r.get('id'))} | {when(r.get('due_at'))} | {when(r.get('completed_at'))} | "
            f"{tr('audit.yes') if r.get('on_time') else tr('audit.no')} | {by(tr, r.get('by'))} | "
            f"{s.get('members', '-')} / {s.get('tokens', '-')} | "
            f"{s.get('confirmed', '-')} / {s.get('removed', '-')} / {s.get('inactive', '-')} | {' '.join(marks)} |"
        )
    return body


def access_review(snapshot: dict[str, Any]) -> dict[str, Any]:
    """The access review from *snapshot*."""
    lang, tr = tr_of(snapshot)
    src, missing = Sources(lang), []
    access = snapshot.get(collect_access.ACCESS) or {}
    members = access.get("members") or {}
    body = [tr("audit.access.intro"), ""]
    if members:
        people = ", ".join(f"{md_inline(k)} {int(v)}" for k, v in members.items())
        mark = src.cite(
            snapshot_ref("membership", "members", members, tr("label_people"))
        )
        body.append(tr("audit.access.members", people=people, mark=mark))
    else:
        body.append(missing_line(lang, tr("audit.access.no_members")))
        missing.append(tr("audit.access.section_members"))
    body += [""] + _tokens(access, src, tr)
    body += [""] + _reviews(access, src, tr, lang, missing)
    changes = access.get("changes") or []
    body += [
        "",
        tr("audit.access.changes_heading"),
        "",
        tr("audit.access.changes_note"),
        "",
    ]
    if changes:
        counts: dict[str, int] = {}
        for c in changes:
            counts[c.get("action")] = counts.get(c.get("action"), 0) + 1
        body.append(
            ", ".join(
                f"{audit_refs.known(tr, 'audit.action', a, 60)} {n}"
                for a, n in sorted(counts.items())
            )
        )
        body += [
            "",
            tr(
                "audit.access.changes_marks",
                marks=audit_refs.marks(
                    src, [row_ref(c, tr) for c in reversed(changes)]
                ),
            ),
        ]
    else:
        body.append(tr("audit.access.no_changes"))
    heading = tr(statements.SECTIONS[ACCESS_OUTSIDE][1])
    body += ["", f"## {heading}", ""] + statements.lines(snapshot, ACCESS_OUTSIDE, src)
    return build(
        "audit_access",
        audit_refs.framework(tr, "7.2.4, 7.2.5, 8.6"),
        body,
        src,
        snapshot,
        ACCESS_INPUTS,
        missing,
        persons=[heading],
        statements=statements.filled(snapshot, "audit_access"),
    )


def _cited_rows(snapshot: dict) -> list[dict]:
    """Every audit row the audit documents cite, by sequence number."""
    rows = {r.get("audit_log_id"): r for r in snapshot.get(collect_audit.SEQ) or []}
    access = snapshot.get(collect_access.ACCESS) or {}
    for r in access.get("reviews") or []:
        if r.get("audit_log_id"):
            row = {
                **r,
                "action": "access_review_completed",
                "at": r.get("completed_at"),
            }
            rows.setdefault(r["audit_log_id"], row)
    for r in [
        *(access.get("changes") or []),
        *((snapshot.get(collect_access.SOD) or {}).get("refusals") or []),
    ]:
        rows.setdefault(r.get("audit_log_id"), r)
    return sorted(
        rows.values(), key=lambda r: (r.get("seq") is None, r.get("seq") or 0)
    )


def trail(snapshot: dict[str, Any]) -> dict[str, Any]:
    """The audit-trail extract with its chain verification."""
    lang, tr = tr_of(snapshot)
    src, missing = Sources(lang), [tr("audit.trail.key_section")]
    chain = snapshot.get(collect_audit.CHAIN) or {}
    seen = snapshot.get(collect_audit.OBSERVED) or {}
    body = [tr("audit.trail.intro"), "", tr("audit.trail.verification_heading"), ""]
    status = "broken" if chain.get("broken") else seen.get("status")
    if status in ("intact", "broken"):
        mark = src.cite(snapshot_ref("chain", "audit", chain, tr("audit.label_chain")))
        body.append(
            tr(
                "audit.trail.verified",
                status=audit_refs.known(tr, "audit.chain", status),
                mode=md_inline(seen.get("mode")),
                keyed=tr("audit.trail.key_on")
                if chain.get("key_configured")
                else tr("audit.trail.key_off"),
                mark=mark,
            )
        )
        for b in (seen.get("breaks") or [chain.get("first_break") or {}])[:20]:
            if not b:
                continue
            body.append(
                f"- {tr('audit.trail.break', seq=md_id(b.get('seq')), reason=audit_refs.known(tr, 'audit.break', b.get('reason')))}"
            )
    else:
        body.append(missing_line(lang, tr("audit.trail.no_chain")))
        missing.append(tr("audit.trail.section_chain"))
    head = seen.get("head") or {}
    body += [
        "",
        tr(
            "audit.trail.head",
            rows=seen.get("rows") or 0,
            seq=md_id(head.get("seq")) or "-",
            hash=audit_refs.short(head.get("chain_hash")),
        ),
        "",
        missing_line(lang, tr("audit.trail.no_key_id")),
        "",
        tr("audit.trail.anchors_heading"),
        "",
    ]
    failures = chain.get("anchor_failures") or []
    kinds = chain.get("verified_kinds") or []
    body.append(
        tr(
            "audit.trail.anchors",
            anchoring=tr("audit.yes") if chain.get("anchoring") else tr("audit.no"),
            kinds=", ".join(md_inline(k) for k in kinds) or tr("dash_none"),
            coverage=audit_refs.known(tr, "audit.coverage", seen.get("coverage")),
            verified=seen.get("verified_through") or 0,
            covered=seen.get("covered_through") or 0,
        )
    )
    for f in failures[:20]:
        reason = str(f.get("reason") or "").split(":")[0]
        body.append(
            f"- {tr('audit.trail.failure', kind=md_inline(f.get('kind')), seq=md_id(f.get('seq')), reason=md_inline(reason, 40))}"
        )
    actions = seen.get("actions") or {}
    body += [
        "",
        tr("audit.trail.actions_heading"),
        "",
        tr("audit.trail.actions_note"),
        "",
    ]
    if actions:
        body += [tr("audit.trail.actions_header"), "|---|---|---|"]
        body += [
            f"| {md_inline(a, 60)} | {md_id(n.get('first'))} | {n.get('rows', '-')} |"
            for a, n in actions.items()
        ]
    else:
        body.append(missing_line(lang, tr("audit.trail.no_actions")))
    cited = _cited_rows(snapshot)
    body += [
        "",
        tr("audit.trail.segment_heading"),
        "",
        tr("audit.trail.segment_note"),
        "",
    ]
    if cited:
        body += [tr("audit.trail.segment_header"), "|---|---|---|---|"]
        for r in cited[-MAX_ROWS * 2 :]:
            body.append(
                f"| {md_id(r.get('seq')) or '-'} | {md_inline(r.get('action'), 60)} | {when(r.get('at'))} | {src.cite(row_ref(r, tr))} |"
            )
    else:
        body.append(tr("audit.trail.no_segment"))
    # Coverage of the rows shown, every anchor and its export (issue #872).
    anchors, data = audit_anchor_extract.section(snapshot, cited, tr, lang)
    body += ["", *anchors]
    return build(
        "audit_trail",
        audit_refs.framework(tr, "10.2, 10.3, 10.5"),
        body,
        src,
        snapshot,
        TRAIL_INPUTS,
        missing,
        data=data,
    )
