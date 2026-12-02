"""The COBIT 2019 control matrix of a pack (issue #695).

Which of COBIT 2019's governance and management objectives this project's
records evidence. A row is an objective, named by its identifier and its
short name only (``OBJECTIVES``): no description, practice, activity, metric
or output text of COBIT is reproduced. That text is ISACA's, and the Owner
reads ISACA's usage guidelines before a pack that names COBIT is published.

The mapping is ours (``MAPPING``): each objective lists the factory controls
of the control matrix (``audit_controls.CONTROLS``, issue #697) whose records
bear on it, and the person sections that state what the records cannot. An
objective's status is computed from those controls' statuses, never written
by a model:

- ``evidenced``: every mapped control is evidenced by this project's records;
- ``partial``: some are, or their records show exceptions;
- ``no record``: no mapped control has a record yet;
- ``person``: no control maps to it, only a person can state it; a filled
  person section is quoted as that person's attestation, a claim, never
  evidence.

No capability level is computed or shown: a rating belongs to a qualified,
independent assessor, and the statuses are evidence for that assessment.
The objectives the organisation targets and the capability it aims at are a
person's section.

Pure; no I/O.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from services.planning.project_docs import audit_controls, statements
from services.planning.project_docs.layout import build, tr_of
from services.planning.project_docs.refs import Sources
from services.planning.project_docs.sanitize import md_inline

EVIDENCED, PARTIAL, NO_RECORD, PERSON = "evidenced", "partial", "no record", "person"
TARGETS = "cobit_matrix.targets"
MANY = 6
# COBIT 2019 objectives by identifier and short name: names, not text.
OBJECTIVES: dict[str, str] = {
    "APO10": "Managed Vendors",
    "APO12": "Managed Risk",
    "APO13": "Managed Security",
    "APO14": "Managed Data",
    "BAI02": "Managed Requirements Definition",
    "BAI03": "Managed Solutions Identification and Build",
    "BAI06": "Managed IT Changes",
    "BAI07": "Managed IT Change Acceptance and Transitioning",
    "DSS02": "Managed Service Requests and Incidents",
    "DSS03": "Managed Problems",
    "DSS04": "Managed Continuity",
    "DSS05": "Managed Security Services",
    "DSS06": "Managed Business Process Controls",
    "MEA02": "Managed System of Internal Control",
}
# Objective -> (control ids of ``audit_controls.CONTROLS``, person sections):
# our reading of which records bear on which objective, never COBIT's text.
MAPPING: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "APO10": ((), ("audit_scope.third_parties",)),
    "APO12": (("CM-3", "PB-1"), ("audit_risk.register", "audit_risk.targeted")),
    "APO13": (("DV-2", "DV-3"), ()),
    "APO14": ((), ("audit_scope.data",)),
    "BAI02": (("CM-1",), ()),
    "BAI03": (("CM-2", "DV-1", "DV-2"), ()),
    "BAI06": (("CM-1", "CM-3", "CM-4", "SD-1"), ()),
    "BAI07": (("CM-4", "CM-5", "DV-1"), ()),
    "DSS02": (("PB-1",), ()),
    "DSS03": (("PB-1", "CM-2"), ()),
    "DSS04": ((), ("audit_controls.outside",)),
    "DSS05": (("AC-1", "AC-2", "AC-3", "LG-1", "LG-2"), ("audit_access.outside",)),
    "DSS06": (("SD-1", "AC-3", "LG-1"), ()),
    "MEA02": (tuple(c[0] for c in audit_controls.CONTROLS), ()),
}
INPUTS = (
    *audit_controls.INPUTS,
    statements.key_of("audit_access"),
    statements.key_of("audit_risk"),
    statements.key_of("audit_scope"),
    statements.key_of("cobit_matrix"),
)


def status_of(controls: list[str], found: dict[str, str]) -> str:
    """Pure: an objective's status from its mapped controls' statuses."""
    if not controls:
        return PERSON
    count = Counter(found.get(c, audit_controls.NO_RECORD) for c in controls)
    if count[audit_controls.EVIDENCED] == len(controls):
        return EVIDENCED
    if count[audit_controls.EVIDENCED] or count[audit_controls.EXCEPTIONS]:
        return PARTIAL
    return NO_RECORD


def rows(snapshot: dict[str, Any], src: Sources) -> list[dict[str, Any]]:
    """Every objective's row, in identifier order, as plain data; the
    controls' citations go to *src*."""
    controls = {r["id"]: r for r in audit_controls.run(snapshot, src)}
    found = {k: r["status"] for k, r in controls.items()}
    out = []
    for ident in sorted(OBJECTIVES):
        mapped, persons = MAPPING[ident]
        out.append(
            {
                "id": ident,
                "controls": {c: found[c] for c in mapped},
                "persons": list(persons),
                "filled": [s for s in persons if statements.of(snapshot, s)],
                "status": status_of(list(mapped), found),
                # Each control's citations once, in mapping order.
                "marks": " ".join(
                    dict.fromkeys(m for c in mapped if (m := controls[c]["marks"]))
                ),
            }
        )
    return out


def _controls_cell(row: dict, tr) -> str:
    controls = row["controls"]
    if not controls:
        return "-"
    if len(controls) > MANY:
        count = Counter(controls.values())
        return tr(
            "cobit.all_controls",
            evidenced=count[audit_controls.EVIDENCED],
            exceptions=count[audit_controls.EXCEPTIONS],
            none=count[audit_controls.NO_RECORD],
        )
    return ", ".join(f"{c} ({tr('audit.status.' + s)})" for c, s in controls.items())


def _persons_cell(row: dict, tr) -> str:
    parts = []
    for section in row["persons"]:
        name = md_inline(tr(statements.SECTIONS[section][1]), 80)
        state = "cobit.filled" if section in row["filled"] else "cobit.template"
        parts.append(f"{name} ({tr(state)})")
    return "; ".join(parts) or "-"


def document(snapshot: dict[str, Any]) -> dict[str, Any]:
    """The COBIT 2019 control matrix from *snapshot*."""
    lang, tr = tr_of(snapshot)
    src = Sources(lang)
    found = rows(snapshot, src)
    body = [tr("cobit.intro"), "", tr("cobit.header"), "|---|---|---|---|---|"]
    for row in found:
        body.append(
            f"| {row['id']} {OBJECTIVES[row['id']]} | {_controls_cell(row, tr)} | "
            f"{_persons_cell(row, tr)} | {tr('cobit.status.' + row['status'])} | "
            f"{row['marks'] or '-'} |"
        )
    count = Counter(r["status"] for r in found)
    body += [
        "",
        tr(
            "cobit.summary",
            evidenced=count[EVIDENCED],
            partial=count[PARTIAL],
            none=count[NO_RECORD],
            person=count[PERSON],
        ),
        "",
        tr("cobit.statuses"),
        "",
        tr("cobit.no_capability"),
    ]
    heading = tr(statements.SECTIONS[TARGETS][1])
    body += ["", f"## {heading}", ""] + statements.lines(snapshot, TARGETS, src)
    missing = [
        f"{r['id']} {OBJECTIVES[r['id']]}" for r in found if r["status"] == NO_RECORD
    ]
    return build(
        "cobit_matrix",
        tr("cobit.framework"),
        body,
        src,
        snapshot,
        INPUTS,
        missing,
        persons=[heading],
        statements=statements.filled(snapshot, "cobit_matrix"),
        data={
            "objectives": [
                {"id": r["id"], "status": r["status"], "controls": list(r["controls"])}
                for r in found
            ]
        },
    )
