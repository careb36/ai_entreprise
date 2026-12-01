"""The scope and data-flow statement and the secure SDLC report of a pack (issue #697).

Two of the ten audit-ready documents (``audit_refs``):

- **Scope and data-flow statement** (``audit_scope.md``; PCI DSS 12.5.2,
  12.8): the systems the architecture records (its modules), the stores and
  infrastructure the stack discovery read, the data flows (each interface,
  from the module that provides it to its consumers, or across the system's
  boundary when no module consumes it), the third parties the factory
  connects the project to (the notification and chat channels on, the code
  host a release was published to, the model providers behind the LLM
  proxy), and the statement that La Fabrique itself is a connected system
  when the project is in PCI DSS scope. Which data the project handles and
  the third parties' attestations are a person's sections.
- **Secure SDLC report** (``audit_sdlc.md``; PCI DSS 6.2, 6.3.2, 6.4.3,
  6.5.5, 6.5.6): the phases and their records (the approved specification,
  the architecture's decisions, the person's review, the tests the Verifier
  ran, the dependency, secret and code scans, the security tests), then per
  release the outcomes of its deliveries. What the factory does not record
  (a threat model per project, scan triage, an SBOM, a scan of test data for
  card numbers, a script integrity check of payment pages) is said, never
  filled.

Pure; no I/O.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from services.planning import wstg_plan
from services.planning.project_docs import (
    audit_refs,
    collect_audit,
    statements,
    texts,
    transition,
    wstg_status,
)
from services.planning.project_docs.audit_controls import SCANS
from services.planning.project_docs.control_docs import arch_ref, cell, rule_ref
from services.planning.project_docs.layout import build, missing_line, tr_of
from services.planning.project_docs.log_docs import verification_ref
from services.planning.project_docs.refs import Sources, digest, ref
from services.planning.project_docs.sanitize import md_id, md_inline
from services.planning.project_docs.scope_docs import spec_ref
from services.planning.project_docs.transition_docs import integration_ref

DATA, THIRD = "audit_scope.data", "audit_scope.third_parties"
SCOPE_INPUTS = (
    "architecture",
    "stack",
    "communications",
    "transition",
    statements.key_of("audit_scope"),
)
SDLC_INPUTS = (
    "specification",
    "architecture",
    "stack",
    "transition",
    collect_audit.SDLC,
    *wstg_status.INPUTS,
)


def _module_ref(module: dict, lang: str) -> dict:
    return ref(
        "module",
        module.get("id"),
        sha256=digest(module),
        label=md_inline(module.get("name"), 60),
    )


def _interface_ref(item: dict) -> dict:
    return ref(
        "interface",
        item.get("id"),
        sha256=digest(item),
        label=md_inline(item.get("name"), 60),
    )


def _systems(snapshot, src, tr, lang, missing) -> list[str]:
    arch = snapshot.get("architecture")
    body = [tr("audit.scope.systems_heading"), ""]
    if not arch or not arch.get("modules"):
        missing.append(tr("audit.scope.section_systems"))
        return body + [missing_line(lang, tr("audit.scope.no_modules"))]
    body += [
        tr("audit.scope.systems_intro", mark=src.cite(arch_ref(arch, lang))),
        "",
        tr("audit.scope.systems_header"),
        "|---|---|---|---|",
    ]
    for m in arch["modules"]:
        body.append(
            f"| {md_id(m.get('id'))} {cell(m.get('name'), 60)} | {cell(m.get('responsibility'), 160)} | {cell(m.get('path'), 80)} | {src.cite(_module_ref(m, lang))} |"
        )
    return body


def _stores(snapshot, src, tr, lang) -> list[str]:
    stack = snapshot.get("stack")
    if not stack:
        return [missing_line(lang, tr("audit.scope.no_stack"))]
    mark = src.cite(
        ref(
            "discovery",
            stack.get("discovery_id"),
            sha256=stack.get("sha256"),
            label=tr("label_stack"),
        )
    )
    return [
        tr(
            "audit.scope.stores",
            databases=", ".join(md_inline(d) for d in stack.get("databases") or [])
            or tr("dash_none"),
            infrastructure=", ".join(
                md_inline(i) for i in stack.get("infrastructure") or []
            )
            or tr("dash_none"),
            mark=mark,
        )
    ]


def _flows(snapshot, src, tr, lang, missing) -> list[str]:
    arch = snapshot.get("architecture") or {}
    interfaces = arch.get("interfaces") or []
    body = [tr("audit.scope.flows_heading"), ""]
    if not interfaces:
        missing.append(tr("audit.scope.section_flows"))
        return body + [missing_line(lang, tr("audit.scope.no_interfaces"))]
    names = {m.get("id"): m.get("name") for m in arch.get("modules") or []}
    body += [tr("audit.scope.flows_header"), "|---|---|---|---|---|"]
    for item in interfaces:
        consumers = [
            f"{md_id(c)} {cell(names.get(c), 40)}" for c in item.get("consumers") or []
        ]
        to = ", ".join(consumers) or tr("audit.scope.boundary")
        provider = item.get("module_id")
        body.append(
            f"| {md_id(item.get('id'))} {cell(item.get('name'), 60)} | {cell(item.get('kind'), 20)} | "
            f"{md_id(provider)} {cell(names.get(provider), 40)} | {to} | {src.cite(_interface_ref(item))} |"
        )
    return body


def _third_parties(snapshot, src, tr) -> list[str]:
    comms = snapshot.get("communications") or {}
    rows = []
    hook = comms.get("webhook") or {}
    if hook.get("enabled"):
        rows.append(
            (
                tr("audit.scope.tp.webhook"),
                src.cite(ref("webhook", hook.get("id"), sha256=hook.get("sha256"))),
            )
        )
    for chat in comms.get("chat") or []:
        if chat.get("enabled"):
            rows.append(
                (
                    tr(
                        "audit.scope.tp.chat",
                        provider=md_inline(chat.get("provider"), 20),
                    ),
                    src.cite(ref("chat", chat.get("id"), sha256=chat.get("sha256"))),
                )
            )
    hosts: dict[str, list] = {}
    for release in transition.releases(snapshot):
        for pub in release.get("publications") or []:
            if pub.get("provider"):
                hosts.setdefault(str(pub["provider"]), []).append(
                    integration_ref(release, tr)
                )
    for host, refs in sorted(hosts.items()):
        rows.append(
            (
                tr("audit.scope.tp.host", host=md_inline(host, 30)),
                audit_refs.marks(src, refs),
            )
        )
    rows.append(
        (
            tr("audit.scope.tp.models"),
            src.cite(rule_ref(audit_refs.PROXY_DOC, tr("audit.scope.rule_proxy"))),
        )
    )
    body = [
        tr("audit.scope.third_heading"),
        "",
        tr("audit.scope.third_header"),
        "|---|---|",
    ]
    return body + [f"| {a} | {b} |" for a, b in rows]


def scope(snapshot: dict[str, Any]) -> dict[str, Any]:
    """The scope and data-flow statement from *snapshot*."""
    lang, tr = tr_of(snapshot)
    src, missing = Sources(lang), []
    body = [tr("audit.scope.intro"), ""]
    body += _systems(snapshot, src, tr, lang, missing) + [""]
    body += _stores(snapshot, src, tr, lang) + [""]
    body += _flows(snapshot, src, tr, lang, missing) + [""]
    body += _third_parties(snapshot, src, tr) + [""]
    body += [
        tr("audit.scope.factory_heading"),
        "",
        tr(
            "audit.scope.factory",
            mark=src.cite(
                rule_ref(audit_refs.DAEMON_DOC, tr("audit.scope.rule_factory"))
            ),
        ),
    ]
    persons = []
    for section in (DATA, THIRD):
        heading = tr(statements.SECTIONS[section][1])
        persons.append(heading)
        body += ["", f"## {heading}", ""] + statements.lines(snapshot, section, src)
    return build(
        "audit_scope",
        audit_refs.framework(tr, "12.5.2, 12.8"),
        body,
        src,
        snapshot,
        SCOPE_INPUTS,
        missing,
        persons=persons,
        statements=statements.filled(snapshot, "audit_scope"),
    )


# --- the secure SDLC report ------------------------------------------------------


def _outcomes(entries: list[dict], key: str, tr) -> str:
    count = Counter((e.get("checks") or {}).get(key) for e in entries)
    count.pop(None, None)
    if not count:
        return tr("audit.sdlc.not_recorded")
    return ", ".join(
        f"{audit_refs.known(tr, 'audit.outcome', k)} {n}"
        for k, n in sorted(count.items())
    )


def _phases(snapshot, src, tr, lang, missing) -> list[str]:
    spec, arch = snapshot.get("specification"), snapshot.get("architecture")
    entries = [e for e in snapshot.get(collect_audit.SDLC) or [] if isinstance(e, dict)]
    found = transition.releases(snapshot)
    rows: list[tuple[str, str, str, str]] = []
    if spec:
        state = (
            tr("audit.sdlc.approved_on", date=audit_refs.when(spec.get("approved_at")))
            if spec.get("approved_at")
            else texts.status(lang, spec.get("status"))
        )
        rows.append(
            (
                "requirements",
                tr(
                    "audit.sdlc.spec",
                    id=md_id(spec.get("id")),
                    version=md_id(spec.get("version")),
                    state=state,
                ),
                "6.2",
                src.cite(spec_ref(spec, lang)),
            )
        )
    else:
        rows.append(("requirements", tr("audit.sdlc.none"), "6.2", "-"))
    if arch:
        rows.append(
            (
                "design",
                tr("audit.sdlc.arch", decisions=len(arch.get("decisions") or [])),
                "6.2",
                src.cite(arch_ref(arch, lang)),
            )
        )
    else:
        rows.append(("design", tr("audit.sdlc.none"), "6.2", "-"))
    rows.append(("threat_model", tr("audit.sdlc.no_threat_model"), "6.2", "-"))
    reviewed = [r for r in found if (r.get("review") or {}).get("event") == "approve"]
    rows.append(
        (
            "review",
            tr("audit.sdlc.reviewed", part=len(reviewed), whole=len(found)),
            "6.2",
            audit_refs.marks(src, [integration_ref(r, tr) for r in found]) or "-",
        )
    )
    test_marks = (
        audit_refs.marks(src, [verification_ref(e, lang) for e in entries]) or "-"
    )
    rows.append(("tests", _outcomes(entries, "tests_run", tr), "6.2", test_marks))
    for scan in SCANS:
        rows.append((scan, _outcomes(entries, scan, tr), "6.2", test_marks))
    count = wstg_status.counts(wstg_status.rows(snapshot, wstg_plan.plan(snapshot)))
    rows.append(
        (
            "security_tests",
            tr(
                "audit.sdlc.wstg",
                passed=count[wstg_status.OBSERVED_PASS],
                failed=count[wstg_status.OBSERVED_FAIL],
                not_run=count[wstg_status.NOT_RUN],
                manual=count[wstg_status.NEEDS_MANUAL],
            ),
            "6.2",
            "-",
        )
    )
    for phase, pci in (
        ("triage", "6.3"),
        ("sbom", "6.3.2"),
        ("scripts", "6.4.3"),
        ("card_data", "6.5.5, 6.5.6"),
    ):
        rows.append((phase, tr("audit.sdlc.no_record"), pci, "-"))
        missing.append(tr(f"audit.sdlc.phase.{phase}"))
    if not spec and not entries:
        missing.insert(0, tr("audit.sdlc.section_records"))
    body = [
        tr("audit.sdlc.phases_heading"),
        "",
        tr("audit.sdlc.phases_header"),
        "|---|---|---|---|",
    ]
    return body + [
        f"| {tr('audit.sdlc.phase.' + p)} | {r} | {pci} | {m} |"
        for p, r, pci, m in rows
    ]


def _releases(snapshot, src, tr, lang) -> list[str]:
    found = transition.releases(snapshot)
    body = [tr("audit.sdlc.releases_heading"), ""]
    if not found:
        return body + [missing_line(lang, tr("audit.changes.no_releases"))]
    by_verification = {
        e.get("verification_id"): e for e in snapshot.get(collect_audit.SDLC) or []
    }
    body += [tr("audit.sdlc.releases_header"), "|---|---|---|---|---|---|---|---|"]
    for release in found:
        shipped = transition.delivered(release)
        entries = [
            by_verification[t["verification_id"]]
            for t in shipped
            if t.get("verification_id") in by_verification
        ]
        review = release.get("review") or {}
        body.append(
            f"| {tr('audit.changes.release', sprint=md_id(release.get('sprint_id')), id=md_id(release.get('integration_id')))} | "
            f"{len(shipped)} | {_outcomes(entries, 'tests_run', tr)} | "
            + " | ".join(_outcomes(entries, scan, tr) for scan in SCANS)
            + f" | {audit_refs.known(tr, 'transition.event', review.get('event')) if review else tr('audit.sdlc.no_review')} | "
            f"{src.cite(integration_ref(release, tr))} |"
        )
    return body


def sdlc(snapshot: dict[str, Any]) -> dict[str, Any]:
    """The secure SDLC report from *snapshot*."""
    lang, tr = tr_of(snapshot)
    src, missing = Sources(lang), []
    body = [tr("audit.sdlc.intro"), ""]
    body += _phases(snapshot, src, tr, lang, missing) + [""]
    body += _releases(snapshot, src, tr, lang)
    return build(
        "audit_sdlc",
        audit_refs.framework(tr, "6.2, 6.3.2, 6.4.3, 6.5.5, 6.5.6"),
        body,
        src,
        snapshot,
        SDLC_INPUTS,
        missing,
    )
