"""A company's stored workflow definitions: drafts, versions and who puts one
in force (``docs/WORKFLOWS.md`` §4, §5 and §9 decision 2, slice 2; issue
#829).

- ``draft`` stores a definition a Manager wrote as a new version of its
  name: the backend sets ``version`` (one more than the name's latest), keeps
  the definition as the validator would keep it (``run_tests`` added back
  while delivery tests run) and computes its sha256 over that, never reading
  one from the request (POSITIONING.md, rule 6). A first version takes a
  name no version has; ``revises`` opens the next version of a name. A draft
  may hold refusals: it is stored so it can be read and fixed, never
  activated. Names under ``fabrique.`` are the built-ins'. Audited
  ``workflow_drafted``.
- ``check`` is ``POST /v1/workflows/{id}/validate``: the validator on the
  stored graph with today's delivery tests, and whether the stored sha256
  still matches the graph. It writes nothing.
- ``activate`` is a signed-in human Owner's (the router refuses an API token
  and every other role; ``change_workflow`` is in
  ``manager_policy.ALWAYS_ESCALATE``, so the Manager agent never does it, at
  any autonomy level: §9 decision 2, I4). It is a 409 while the validator
  refuses anything or the digest no longer matches. The version of the same
  name it replaces is retired in the same transaction; at most one version
  of a name is active (a partial unique index), and the move from the
  expected status is a conditional update, so two activations at once
  cannot both win. A retired version may be activated again by hand.
  ``deactivate`` retires the active version; ``reject`` closes a draft.
  Each is audited with the account, the version and its sha256, in the
  transaction of the change.

Since slice 3 the worker runs an active work version (``workflow_engine``):
it replaces the built-in of the task kind it applies to, for tasks started
after its activation. So ``check`` also says whether this engine runs the
version as written (``contracts/workflow_plan``: what it cannot run yet, by
name, with the slice that brings it), and activation is a 409 while it
cannot (``engine_unsupported``) or while another unbound active work
version applies to the same kind (``kind_taken``): the engine never runs
part of a definition, and never chooses between two. Since slice 5 a name a
binding names applies only where it is bound (``workflow_bindings``): it
takes no part in ``kind_taken``, a version that no longer fits a binding's
kind is a 409 ``binding_kind_mismatch``, and a bound version cannot be
deactivated (``workflow_bound``) until it is unbound. Since slice 8 an
after-done or sprint-close version runs where a binding of the ``done``
point or the sprint's close names it (``workflow_release``), and its
activation is a 409 too while the engine cannot run it.

Since slice 6 (§3.6) an activation records the version it retired
(``replaced_id``) and the numbers to beat (``workflow_measure.baseline_for``),
and clears any earlier measurement: a version activated again is measured
again. ``revert`` is the platform's only change of what is in force
(``workflow_revert``): the measured version becomes ``reverted`` and the one
it replaced, which an Owner had activated, is active again, in one
transaction of conditional updates, audited ``workflow_reverted``. A draft
may carry a ScrumMaster's proposal (``workflow_proposals``): its proposer,
its reason (a claim) and the platform's numbers, audited
``workflow_proposed``; it is activated, like any draft, only by an Owner.

Taken from Aixle Flow (Apache 2.0), read as data only: versioned
definitions, a new version instead of an edit, and the digest computed by
the server and pinned to the version.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from config import settings
from models import WorkflowDefinition
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, func, select

from services.contracts import refusals, workflow_plan, workflow_validation, workflows
from services.loop import workflow_bindings, workflow_measure
from services.platform.agent_service import AgentService

DRAFT, ACTIVE, RETIRED, REJECTED = "draft", "active", "retired", "rejected"
REVERTED = "reverted"
STATUSES = (DRAFT, ACTIVE, RETIRED, REJECTED, REVERTED)
# Who the platform's own changes are recorded as (slice 6).
PLATFORM = "platform:workflows"
# The built-ins' names (``contracts/workflows.DEFAULT_NAME`` and the rest).
RESERVED_PREFIX = "fabrique."
# The canonical JSON of a definition, at most (20 steps fit many times over).
MAX_BYTES = 64 * 1024
TOKEN = "api-token:"


class WorkflowRefused(ValueError):
    def __init__(self, status: int, reason: str, detail: str, **extra: Any):
        super().__init__(detail)
        self.status = status
        self.detail = refusals.body(detail, reason=reason, detail=detail, **extra)


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def delivery_tests() -> bool:
    """Whether the deployment runs delivery tests, as ``workflow_view`` reads it."""
    return bool(settings.DELIVERY_TESTS_ENABLED)


def audit(session: Session, row: WorkflowDefinition, by: str, action: str, **result):
    AgentService().audit_interaction(
        session=session,
        company_id=row.company_id,
        interaction_id=f"company:{row.company_id}:workflows",
        # An API token acts as ``api-token:<id>``; a person as ``human:<email>``;
        # the platform and an agent (``agent:<role>``) as themselves.
        agent_id=by if by.startswith((TOKEN, "platform:", "agent:")) else f"human:{by}",
        action=action,
        details={"company_id": str(row.company_id), "workflow_id": row.id},
        result={
            "name": row.name,
            "version": row.version,
            "graph_sha256": row.graph_sha256,
            **result,
        },
        decision_signature=None,
        cost_tokens=0,
        commit=False,
    )


def by_id(session: Session, workflow_id: int) -> WorkflowDefinition | None:
    return session.get(WorkflowDefinition, workflow_id)


def listing(session: Session, company_id: int) -> list[WorkflowDefinition]:
    return list(
        session.exec(
            select(WorkflowDefinition)
            .where(WorkflowDefinition.company_id == company_id)
            .order_by(WorkflowDefinition.name, WorkflowDefinition.version.desc())
        ).all()
    )


def active_of(
    session: Session, company_id: int, name: str
) -> WorkflowDefinition | None:
    return session.exec(
        select(WorkflowDefinition).where(
            WorkflowDefinition.company_id == company_id,
            WorkflowDefinition.name == name,
            WorkflowDefinition.status == ACTIVE,
        )
    ).first()


def builtins() -> list[dict[str, Any]]:
    """The built-in definitions, which apply while nothing is bound: read-only."""
    tests = delivery_tests()
    out = []
    for lifecycle, kind in (
        (workflows.WORK, None),
        (workflows.WORK, workflows.ACCEPTANCE_TESTS_KIND),
        (workflows.SPRINT_CLOSE, None),
    ):
        graph = workflows.builtin_for(lifecycle, kind, delivery_tests=tests)
        if graph is None:
            continue
        out.append(
            {
                "name": graph["name"],
                "version": graph["version"],
                "lifecycle": lifecycle,
                "kind": kind,
                "graph": graph,
                "graph_sha256": workflows.definition_sha256(graph),
            }
        )
    return out


def name_and_lifecycle(definition: Any) -> tuple[str, str]:
    """What the row's columns need; the rest is the validator's to judge."""
    if not isinstance(definition, dict):
        raise WorkflowRefused(
            422, "not_an_object", refusals.say("workflow_not_an_object")
        )
    try:
        size = len(workflows.canonical_json(definition).encode("utf-8"))
    except UnicodeEncodeError:  # Half of a surrogate pair: no byte form to store.
        raise WorkflowRefused(
            422, "not_text", refusals.say("workflow_not_text")
        ) from None
    if size > MAX_BYTES:
        raise WorkflowRefused(
            413, "too_large", refusals.say("workflow_too_large", limit=MAX_BYTES)
        )
    name = definition.get("name")
    if not isinstance(name, str) or not workflow_validation.NAME.match(name):
        raise WorkflowRefused(
            422, "name_invalid", refusals.say("workflow_name_invalid")
        )
    if name.startswith(RESERVED_PREFIX):
        raise WorkflowRefused(
            422,
            "name_reserved",
            refusals.say("workflow_name_reserved", prefix=RESERVED_PREFIX),
        )
    lifecycle = definition.get("lifecycle")
    if lifecycle not in workflows.LIFECYCLES:
        raise WorkflowRefused(
            422,
            "lifecycle_invalid",
            refusals.say("workflow_lifecycle", lifecycles=workflows.LIFECYCLES),
        )
    return name, lifecycle


def draft(
    session: Session,
    company_id: int,
    definition: Any,
    *,
    by: str,
    user_id: int | None,
    revises: WorkflowDefinition | None = None,
    proposal: dict[str, Any] | None = None,
) -> WorkflowDefinition:
    """Store *definition* as a draft: a first version, or the next of
    *revises*; *proposal* (``proposed_by``, ``claim``, ``evidence``) when an
    agent proposed it."""
    name, lifecycle = name_and_lifecycle(definition)
    latest = session.exec(
        select(func.max(WorkflowDefinition.version)).where(
            WorkflowDefinition.company_id == company_id,
            WorkflowDefinition.name == name,
        )
    ).one()
    if revises is None and latest is not None:
        raise WorkflowRefused(
            409, "name_taken", refusals.say("workflow_name_taken", name=name)
        )
    if revises is not None and (name, lifecycle) != (revises.name, revises.lifecycle):
        raise WorkflowRefused(
            422, "revision_mismatch", refusals.say("workflow_revision_mismatch")
        )
    graph = {**definition, "version": (latest or 0) + 1}
    kept = workflow_validation.validate(graph, delivery_tests=delivery_tests())
    graph = kept["definition"] or graph
    row = WorkflowDefinition(
        company_id=company_id,
        name=name,
        version=graph["version"],
        lifecycle=lifecycle,
        graph=graph,
        graph_sha256=workflows.definition_sha256(graph),
        supersedes_id=revises.id if revises is not None else None,
        created_by=by,
        created_by_user_id=user_id,
        proposed_by=(proposal or {}).get("proposed_by"),
        proposal_claim=(proposal or {}).get("claim"),
        proposal_evidence=(proposal or {}).get("evidence"),
    )
    session.add(row)
    try:
        session.flush()
    except IntegrityError as exc:
        session.rollback()
        raise WorkflowRefused(
            409, "changed_concurrently", refusals.say("workflow_saved_at_once")
        ) from exc
    audit(
        session,
        row,
        by,
        "workflow_proposed" if proposal else "workflow_drafted",
        supersedes_id=row.supersedes_id,
        proposed_by=row.proposed_by,
        valid=kept["valid"],
        refusals=[r["reason"] for r in kept["refusals"]],
    )
    session.commit()
    session.refresh(row)
    return row


def check(row: WorkflowDefinition) -> dict[str, Any]:
    """The validator on the stored graph today, and whether its digest holds."""
    graph = row.graph or {}
    reading = workflow_validation.validate(graph, delivery_tests=delivery_tests())
    computed = workflows.definition_sha256(graph)
    intact = computed == row.graph_sha256
    engine = _engine_reading(row, reading)
    return {
        "valid": reading["valid"],
        "refusals": reading["refusals"],
        "notes": reading["notes"],
        "delivery_tests": delivery_tests(),
        "graph_sha256": row.graph_sha256,
        "computed_sha256": computed,
        "intact": intact,
        "engine": engine,
        "can_activate": row.status in (DRAFT, RETIRED, REVERTED)
        and reading["valid"]
        and intact
        and not engine["refusals"],
    }


def _engine_reading(row: WorkflowDefinition, reading: dict[str, Any]) -> dict:
    """Whether the engine runs the version as written (slice 3; after-done
    and sprint-close versions since slice 8): what it cannot run blocks its
    activation."""
    if not reading["valid"]:
        return {"runs": False, "applies": True, "refusals": []}
    plan = workflow_plan.plan(row.graph or {})
    return {"runs": plan["runs"], "applies": True, "refusals": plan["refusals"]}


def same_kind(session: Session, row: WorkflowDefinition) -> WorkflowDefinition | None:
    """Another unbound active work version that applies to the kind *row*
    applies to, when *row* is unbound too: a bound name applies only where
    its bindings say (slice 5)."""
    if row.lifecycle != workflows.WORK:
        return None
    if workflow_bindings.of_name(session, row.company_id, row.name):
        return None
    kind = (row.graph or {}).get("applies_to") or {}
    others = [
        o
        for o in workflow_bindings.unbound_active(session, row.company_id)
        if o.name != row.name
    ]
    return next(
        (
            o
            for o in others
            if ((o.graph or {}).get("applies_to") or {}).get("kind") == kind.get("kind")
        ),
        None,
    )


def _move(
    session: Session, row: WorkflowDefinition, expected: str, **values: Any
) -> None:
    """Move *row* from *expected*, or 409 when another request did first."""
    moved = session.exec(
        update(WorkflowDefinition)
        .where(WorkflowDefinition.id == row.id, WorkflowDefinition.status == expected)
        .values(**values)
    )
    if moved.rowcount != 1:
        session.rollback()
        raise WorkflowRefused(
            409, "changed_concurrently", refusals.say("workflow_changed")
        )


def _require(row: WorkflowDefinition, *statuses: str, action: str) -> str:
    if row.status not in statuses:
        raise WorkflowRefused(
            409,
            "wrong_status",
            refusals.say("workflow_wrong_status", status=row.status, action=action),
        )
    return row.status


def activate(
    session: Session, row: WorkflowDefinition, *, by: str, user_id: int | None
) -> WorkflowDefinition:
    """Put *row* in force; the active version of its name is retired."""
    # A reverted version too: the numbers decided, the Owner may overrule.
    expected = _require(row, DRAFT, RETIRED, REVERTED, action="activated")
    reading = check(row)
    if not reading["intact"]:
        raise WorkflowRefused(
            409,
            "digest_mismatch",
            refusals.say("workflow_digest_mismatch"),
            graph_sha256=reading["graph_sha256"],
            computed_sha256=reading["computed_sha256"],
        )
    if not reading["valid"]:
        raise WorkflowRefused(
            409,
            "workflow_invalid",
            refusals.say("workflow_invalid"),
            refusals=reading["refusals"],
        )
    if reading["engine"]["refusals"]:
        raise WorkflowRefused(
            409,
            "engine_unsupported",
            refusals.say("workflow_unsupported"),
            refusals=reading["engine"]["refusals"],
        )
    kind = ((row.graph or {}).get("applies_to") or {}).get("kind")
    for binding in workflow_bindings.of_name(session, row.company_id, row.name):
        if not workflow_bindings.kind_fits(binding.kind, kind):
            raise WorkflowRefused(
                409,
                "binding_kind_mismatch",
                refusals.say(
                    "workflow_bound_for_other_kind",
                    name=row.name,
                    bound_kind=refusals.known("kind", binding.kind or "any kind"),
                    kind=refusals.known("kind", kind or "any kind"),
                ),
            )
    if (other := same_kind(session, row)) is not None:
        raise WorkflowRefused(
            409,
            "kind_taken",
            refusals.say("workflow_kind_taken", name=other.name, version=other.version),
        )
    now = _now()
    replaced = active_of(session, row.company_id, row.name)
    baseline = workflow_measure.baseline_for(session, row)
    if replaced is not None:
        _move(
            session,
            replaced,
            ACTIVE,
            status=RETIRED,
            deactivated_by=by,
            deactivated_at=now,
        )
    _move(
        session,
        row,
        expected,
        status=ACTIVE,
        activated_by=by,
        activated_by_user_id=user_id,
        activated_at=now,
        deactivated_by=None,
        deactivated_at=None,
        replaced_id=replaced.id if replaced else None,
        baseline=baseline,
        measurement=None,
        result=None,
        measured_at=None,
    )
    audit(
        session,
        row,
        by,
        "workflow_activated",
        replaced_version=replaced.version if replaced else None,
        replaced_sha256=replaced.graph_sha256 if replaced else None,
        notes=[n["note"] for n in reading["notes"]],
        baseline=baseline,
    )
    try:
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise WorkflowRefused(
            409, "changed_concurrently", refusals.say("workflow_activated_at_once")
        ) from exc
    session.refresh(row)
    return row


def revert(
    session: Session,
    row: WorkflowDefinition,
    previous: WorkflowDefinition | None,
    *,
    measurement: dict[str, Any],
    reasons: list[str],
) -> None:
    """The platform's revert of the active *row* (slice 6): *row* becomes
    ``reverted`` and *previous*, the retired version an Owner had activated
    and *row* replaced, is active again; with no *previous* the built-in
    applies again. Committed by the caller."""
    now = _now()
    _move(
        session,
        row,
        ACTIVE,
        status=REVERTED,
        deactivated_by=PLATFORM,
        deactivated_at=now,
        measurement={**measurement, "reasons": reasons},
        result=workflow_measure.REVERTED,
        measured_at=now,
    )
    if previous is not None:
        _move(
            session,
            previous,
            RETIRED,
            status=ACTIVE,
            activated_by=PLATFORM,
            activated_by_user_id=None,
            activated_at=now,
            deactivated_by=None,
            deactivated_at=None,
            # Brought back, not chosen again: never measured again.
            result=previous.result or "restored",
        )
    audit(
        session,
        row,
        PLATFORM,
        "workflow_reverted",
        reasons=reasons,
        baseline=row.baseline,
        measurement=measurement,
        restored_id=previous.id if previous else None,
        restored_version=previous.version if previous else None,
        restored_sha256=previous.graph_sha256 if previous else None,
    )


def deactivate(
    session: Session, row: WorkflowDefinition, *, by: str
) -> WorkflowDefinition:
    """Retire the active *row*: the built-in applies again where it applied."""
    _require(row, ACTIVE, action="deactivated")
    if workflow_bindings.of_name(session, row.company_id, row.name):
        # Flow's rule: no retiring a definition that is still bound (slice 5).
        raise WorkflowRefused(
            409,
            "workflow_bound",
            refusals.say("workflow_is_bound", name=row.name),
        )
    _move(
        session, row, ACTIVE, status=RETIRED, deactivated_by=by, deactivated_at=_now()
    )
    audit(session, row, by, "workflow_deactivated")
    session.commit()
    session.refresh(row)
    return row


def reject(session: Session, row: WorkflowDefinition, *, by: str) -> WorkflowDefinition:
    """Close a draft without activating it."""
    _require(row, DRAFT, action="rejected")
    _move(
        session, row, DRAFT, status=REJECTED, deactivated_by=by, deactivated_at=_now()
    )
    audit(session, row, by, "workflow_rejected")
    session.commit()
    session.refresh(row)
    return row


def serialize(row: WorkflowDefinition, *, full: bool = True) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": row.id,
        "company_id": row.company_id,
        "name": row.name,
        "version": row.version,
        "lifecycle": row.lifecycle,
        "status": row.status,
        "graph_sha256": row.graph_sha256,
        "supersedes_id": row.supersedes_id,
        "created_by": row.created_by,
        "created_at": _iso(row.created_at),
        "activated_by": row.activated_by,
        "activated_at": _iso(row.activated_at),
        "deactivated_by": row.deactivated_by,
        "deactivated_at": _iso(row.deactivated_at),
        "replaced_id": row.replaced_id,
        "baseline": row.baseline,
        "measurement": row.measurement,
        "result": row.result,
        "measured_at": _iso(row.measured_at),
        "proposed_by": row.proposed_by,
        "proposal_claim": row.proposal_claim,
        "proposal_evidence": row.proposal_evidence,
    }
    reading = check(row)
    out["valid"], out["can_activate"] = reading["valid"], reading["can_activate"]
    if full:
        out["graph"] = row.graph
        out["validation"] = reading
    return out
