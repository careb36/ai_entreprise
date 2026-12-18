"""The ScrumMaster's proposals of work workflow versions, at the sprint's
retrospective (``docs/WORKFLOWS.md`` §3.6 and §7.9, slice 6; issue #829).

The procedures round (``worker/procedures_round``) asks the ScrumMaster one
question after a sprint with rework or blocked tasks; ``request_section``
adds this part to it: the work versions in force with the numbers the
platform measured, the ones reverted or rejected, and the fixed format
``parse_proposals`` reads::

    WORKFLOW
    {"name": "...", "lifecycle": "work", "steps": [...]}
    WHY: <which problem of this sprint it prevents>
    END

What the ScrumMaster writes is a claim. ``propose`` checks each block as
the platform checks a person's draft, and more strictly:

- the JSON parses, the row can hold it and the name is not a built-in's
  (``workflow_definitions.name_and_lifecycle``), and it is a ``work``
  workflow, the only lifecycle measured and run (``lifecycle_later``);
- the validator accepts it (``workflow_invalid``) and the engine runs it as
  written (``engine_unsupported``): an agent's draft that no Owner could
  activate is dropped rather than stored, unlike a person's draft;
- it is not the same as a version the company already has, compared by
  ``proposal_sha256``, the backend's digest of the definition without its
  name and version: the same steps proposed again after a revert or a
  rejection are dropped (``already_decided``), as are a version in force,
  a draft that waits, or a retired version an Owner may activate again;
- at most ``MAX_OPEN`` proposals wait per company (``too_many_open``) and
  ``MAX_PROPOSALS`` are read per retrospective.

A block that passes is stored as a draft (``workflow_definitions.draft``):
a revision of the latest version of its name, or a first version, with its
proposer, the agent's reason (``proposal_claim``) and the numbers the
platform computed (``proposal_evidence``) in separate fields, audited
``workflow_proposed``. The Owners get a ``workflow_proposed`` notice in
their inbox. Nothing here activates anything, at any autonomy level:
activation is a signed-in Owner's (§9 decision 2, I4; ``change_workflow``
is in ``ALWAYS_ESCALATE``), and the version is then measured like any other.
A dropped block is audited ``workflow_proposal_dropped`` with its named
reason, and the team is told.

Reused from the learning context's procedure proposals (``procedures``): the
one retrospective request and its ``WHY:``/``END`` block form, a bound per
retrospective, and dropping what was reverted or rejected before
(``propose(skip_failed=True)``); from the company standards' proposals
(``platform/company_standards_proposals``): the Owners' notice and the
digest comparison.
"""

from __future__ import annotations

import json
import re
from typing import Any

from models import WorkflowDefinition
from sqlmodel import Session, func, select

from services.contracts import workflow_plan, workflow_validation, workflows
from services.loop import workflow_definitions as defs
from services.platform import notifications
from services.platform.agent_service import AgentService
from services.tasks.board import SCRUM_MASTER_ROLE

PROPOSER = f"agent:{SCRUM_MASTER_ROLE}"
# Read per retrospective, and waiting per company.
MAX_PROPOSALS = 1
MAX_OPEN = 3
# The longest block read: a work definition of twenty steps fits many times.
BODY_LIMIT = 16 * 1024
WHY_LIMIT = 1000
# The request's part about workflows stays short.
SECTION_LIMIT = 6000
HISTORY_SHOWN = 6

_PROPOSAL = re.compile(
    r"^WORKFLOW\s*$(?P<body>.*?)^WHY:\s*(?P<why>.+?)\s*$\s*^END\s*$",
    re.MULTILINE | re.DOTALL,
)
_FENCE = re.compile(r"^```[a-z]*\s*|\s*```$")


def proposal_format() -> str:
    """The answer format the ScrumMaster is asked for."""
    return (
        f"You may also propose at most {MAX_PROPOSALS} work workflow version: "
        "the steps a task goes through (produce, run_tests, verify, review, "
        "approve, notify). Propose one only when a different order or set of "
        "steps would have prevented a problem of this sprint. verify is "
        "mandatory, and a task always waits for a person where the rules say "
        "so. Use the name of the workflow you revise, or a new lower-case name "
        "(never one starting with fabrique.). Exactly in this form, the middle "
        "being the definition as one JSON object:\n\n"
        "WORKFLOW\n"
        '{"name": "<name>", "lifecycle": "work", "applies_to": {"kind": null}, '
        '"steps": [{"key": "produce", "type": "produce", "after": []}, ...]}\n'
        "WHY: <which problem of this sprint it prevents>\n"
        "END\n"
        "A workflow version is a proposal: only an Owner puts it in force, and "
        "the board's numbers then keep or revert it."
    )


def parse_proposals(text: str) -> list[dict[str, Any]]:
    """The blocks in the expected form, at most ``MAX_PROPOSALS``; the body
    as written (``definition`` when it is a JSON object, else ``None``)."""
    out: list[dict[str, Any]] = []
    for match in _PROPOSAL.finditer(text or ""):
        body = _FENCE.sub("", match["body"].strip()).strip()
        why = match["why"].strip()[:WHY_LIMIT]
        if not body or not why or len(body) > BODY_LIMIT:
            continue
        try:
            definition = json.loads(body)
        except ValueError:
            definition = None
        if not isinstance(definition, dict):
            definition = None
        out.append({"definition": definition, "why": why})
        if len(out) == MAX_PROPOSALS:
            break
    return out


def proposal_sha256(graph: Any) -> str:
    """The backend's digest of a definition without its name and version:
    what the steps, limits and kind are, whatever the proposal is called."""
    body = {k: v for k, v in (graph or {}).items() if k not in ("name", "version")}
    return workflows.definition_sha256(body)


def open_proposals(session: Session, company_id: int) -> int:
    """The agent's proposals that wait for an Owner."""
    return session.exec(
        select(func.count(WorkflowDefinition.id)).where(
            WorkflowDefinition.company_id == company_id,
            WorkflowDefinition.status == defs.DRAFT,
            WorkflowDefinition.proposed_by.is_not(None),  # type: ignore[union-attr]
        )
    ).one()


def _work_versions(session: Session, company_id: int) -> list[WorkflowDefinition]:
    return list(
        session.exec(
            select(WorkflowDefinition)
            .where(
                WorkflowDefinition.company_id == company_id,
                WorkflowDefinition.lifecycle == workflows.WORK,
            )
            .order_by(WorkflowDefinition.id.desc())  # type: ignore[union-attr]
        ).all()
    )


def already_decided(session: Session, company_id: int, digest: str) -> str | None:
    """Why a proposal with this digest is dropped, or None (module docstring)."""
    for row in _work_versions(session, company_id):
        if proposal_sha256(row.graph) != digest:
            continue
        who = f"{row.name} v{row.version}"
        if row.status in (defs.REVERTED, defs.REJECTED):
            return f"already_decided: the same steps as {who}, which was {row.status}"
        if row.status == defs.RETIRED:
            return (
                f"already_decided: the same steps as {who}, retired; an Owner "
                "may activate it again"
            )
        return f"already_decided: the same steps as {who}, already {row.status}"
    return None


def _numbers(row: WorkflowDefinition) -> str:
    measured = row.measurement or {}
    parts = [
        f"{key} {measured[key]}"
        for key in ("tasks", "rework_per_task", "blocked_rate", "first_attempt_rate")
        if measured.get(key) is not None
    ]
    result = row.result or ("measuring" if row.baseline else "not measured")
    return f"{result}" + (f" ({', '.join(parts)})" if parts else "")


def request_section(session: Session, company_id: int) -> str:
    """The part of the ScrumMaster's request about work workflows: each
    version in force with its graph and the numbers the platform measured,
    the last ones reverted or rejected, and the format."""
    rows = _work_versions(session, company_id)
    active = [r for r in rows if r.status == defs.ACTIVE]
    lines = ["\n\n## Work workflows in force"]
    if not active:
        default = workflows.builtin_for(
            workflows.WORK, None, delivery_tests=defs.delivery_tests()
        )
        lines.append(
            "(none: the built-in runs) "
            + workflows.canonical_json(
                {k: v for k, v in (default or {}).items() if k != "version"}
            )
        )
    for row in active:
        lines.append(
            f"- {row.name} v{row.version}, numbers: {_numbers(row)}\n"
            f"  {workflows.canonical_json(row.graph or {})}"
        )
    ended = [r for r in rows if r.status in (defs.REVERTED, defs.REJECTED)]
    if ended:
        lines.append("Reverted or rejected (do not propose the same steps again):")
        lines += [
            f"- {r.name} v{r.version}: {r.status}, {_numbers(r)}"
            for r in ended[:HISTORY_SHOWN]
        ]
    waiting = open_proposals(session, company_id)
    lines.append(f"Proposals waiting for an Owner: {waiting} of at most {MAX_OPEN}.")
    section = "\n".join(lines)[:SECTION_LIMIT]
    return f"{section}\n\n{proposal_format()}"


def _audit_drop(
    session: Session, company_id: int, sprint_id: int, reason: str, **result: Any
) -> None:
    AgentService().audit_interaction(
        session=session,
        company_id=company_id,
        interaction_id=f"company:{company_id}:workflows",
        agent_id=PROPOSER,
        action="workflow_proposal_dropped",
        details={"company_id": str(company_id), "sprint_id": sprint_id},
        result={"reason": reason, **result},
        decision_signature=None,
        cost_tokens=0,
        commit=False,
    )


def _refusal(prefix: str, refusals: list[dict[str, Any]]) -> str:
    named = ", ".join(sorted({str(r.get("reason")) for r in refusals})) or "-"
    return f"{prefix}: {named}"


def _checked(
    session: Session, company_id: int, definition: Any
) -> tuple[dict[str, Any] | None, WorkflowDefinition | None, str | None]:
    """``(the definition as kept, the version it revises, None)``, or
    ``(None, None, why not)``."""
    if definition is None:
        return None, None, "not_json: the block is not one JSON object"
    try:
        name, lifecycle = defs.name_and_lifecycle(definition)
    except defs.WorkflowRefused as exc:
        return None, None, f"{exc.detail['reason']}: {exc.detail['detail']}"
    if lifecycle != workflows.WORK:
        return None, None, "lifecycle_later: only a work workflow may be proposed"
    latest = session.exec(
        select(WorkflowDefinition)
        .where(
            WorkflowDefinition.company_id == company_id,
            WorkflowDefinition.name == name,
        )
        .order_by(WorkflowDefinition.version.desc())  # type: ignore[union-attr]
    ).first()
    graph = {**definition, "version": (latest.version if latest else 0) + 1}
    kept = workflow_validation.validate(graph, delivery_tests=defs.delivery_tests())
    if not kept["valid"]:
        return None, None, _refusal("workflow_invalid", kept["refusals"])
    plan = workflow_plan.plan(kept["definition"])
    if plan["refusals"]:
        return None, None, _refusal("engine_unsupported", plan["refusals"])
    return kept["definition"], latest, None


def propose(
    session: Session,
    company_id: int,
    sprint_id: int,
    answer: Any,
    observed: dict[str, Any],
) -> list[dict[str, Any]]:
    """Drafts from the ScrumMaster's workflow proposals (module docstring);
    what became of each block. *observed* is the retrospective's numbers the
    platform computed. Commits."""
    outcomes: list[dict[str, Any]] = []
    for block in parse_proposals(answer if isinstance(answer, str) else ""):
        kept, latest, why_not = _checked(session, company_id, block["definition"])
        digest = proposal_sha256(kept) if kept else None
        if why_not is None and open_proposals(session, company_id) >= MAX_OPEN:
            why_not = f"too_many_open: {MAX_OPEN} proposals already wait for an Owner"
        why_not = why_not or already_decided(session, company_id, digest or "")
        row = None
        if why_not is None:
            try:
                row = defs.draft(
                    session,
                    company_id,
                    {k: v for k, v in kept.items() if k != "version"},
                    by=PROPOSER,
                    user_id=None,
                    revises=latest,
                    proposal={
                        "proposed_by": PROPOSER,
                        "claim": block["why"],
                        "evidence": {
                            "sprint_id": sprint_id,
                            "revises_version": latest.version if latest else None,
                            "proposal_sha256": digest,
                            "retrospective": observed,
                        },
                    },
                )
            except defs.WorkflowRefused as exc:
                why_not = f"{exc.detail['reason']}: {exc.detail['detail']}"
        if row is None:
            name = (block["definition"] or {}).get("name")
            _audit_drop(
                session,
                company_id,
                sprint_id,
                why_not or "dropped",
                name=name if isinstance(name, str) else None,
                proposal_sha256=digest,
                claim=block["why"],
            )
            session.commit()
            outcomes.append({"proposed": False, "reason": why_not, "why": block["why"]})
            continue
        notifications.notify(
            session,
            company_id,
            notifications.owners(session, company_id),
            "workflow_proposed",
            row.id,
            dedupe_key=f"workflow_proposed:{row.id}",
        )
        session.commit()
        outcomes.append(
            {
                "proposed": True,
                "name": row.name,
                "version": row.version,
                "why": block["why"],
            }
        )
    return outcomes


def describe(outcome: dict[str, Any]) -> str:
    """One line for the team about a proposal."""
    if outcome["proposed"]:
        return (
            f'Proposed workflow "{outcome["name"]}" v{outcome["version"]} as a '
            "draft; it waits for an Owner and is not in force.\n"
            f"Why (the ScrumMaster's claim): {outcome['why']}"
        )
    return f"A proposed workflow was dropped: {outcome['reason']}"
