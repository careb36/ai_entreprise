import hashlib
import json
from typing import Any
from uuid import UUID

from models.agent_run import AgentRun, Verification
from schemas import AgentRunCreate
from sqlmodel import Session, select

from services.evidence import evidence_origin
from services.platform import locks
from services.platform.agent_service import AgentService

MAX_ARTIFACT_SIZE_BYTES = 2 * 1024 * 1024


class ArtifactTooLargeError(ValueError):
    pass


def _correlation_id(payload: AgentRunCreate) -> UUID | None:
    """The async run's outbox correlation id (an extra field), or ``None``.

    The task worker passes the id the assignment carried; a value that is not
    a UUID is left out rather than refusing the run.
    """
    raw = getattr(payload, "correlation_id", None)
    if not raw:
        return None
    try:
        return raw if isinstance(raw, UUID) else UUID(str(raw))
    except ValueError:
        return None


def _head_commit(subject: Any) -> Any:
    return subject.get("head_sha") if isinstance(subject, dict) else None


def _sent_again(run: AgentRun, payload: AgentRunCreate, artifact_digest: str) -> bool:
    """Whether *payload* is *run* once more: the same artifact and claims, on
    the same commit when they name one (a rebase may keep both, and what CI
    said of one commit is not said of another)."""
    return (
        run.artifact_digest == artifact_digest
        and json.dumps(run.claims, sort_keys=True)
        == json.dumps(payload.claims, sort_keys=True)
        and _head_commit(run.subject) == _head_commit(payload.subject)
    )


def ingest_agent_run(
    session: Session, payload: AgentRunCreate
) -> tuple[AgentRun, bool]:
    artifact_size = len(payload.artifact.encode("utf-8"))
    if artifact_size > MAX_ARTIFACT_SIZE_BYTES:
        raise ArtifactTooLargeError("artifact exceeds the 2 MiB limit")

    artifact_digest = hashlib.sha256(payload.artifact.encode("utf-8")).hexdigest()
    # Until the commit: the same work sent twice at once is one run, and two
    # deliveries of one reference take a number each.
    locks.in_transaction(
        session, locks.RUN_VERSION, f"{payload.company_id}:{payload.external_ref}"
    )
    recorded = select(AgentRun).where(
        AgentRun.company_id == payload.company_id,
        AgentRun.external_ref == payload.external_ref,
    )
    newest_first = AgentRun.version.desc()  # type: ignore[attr-defined]
    latest = session.exec(recorded.order_by(newest_first)).first()
    # The versions of a reference are numbered together, but what was sent
    # again is looked for among the same producer's: another producer's work
    # is another run, whatever it holds.
    same_producer = recorded.where(AgentRun.producer == payload.producer)
    previous = session.exec(same_producer.order_by(newest_first)).first()
    if previous is not None and _sent_again(previous, payload, artifact_digest):
        return previous, False
    version = latest.version + 1 if latest is not None else 1

    run = AgentRun(
        company_id=payload.company_id,
        external_ref=payload.external_ref,
        version=version,
        producer=payload.producer,
        model=payload.model,
        agent_role=payload.agent_role,
        subject=payload.subject,
        claims=payload.claims,
        artifact_text=payload.artifact,
        artifact_digest=artifact_digest,
        artifact_size=artifact_size,
        started_at=payload.started_at,
        finished_at=payload.finished_at,
        correlation_id=_correlation_id(payload),
    )
    session.add(run)
    session.flush()

    audit_log = AgentService().audit_interaction(
        session=session,
        company_id=run.company_id,
        interaction_id=f"agent-run:{payload.external_ref}",
        agent_id=payload.producer,
        action="agent_run_ingested",
        details={
            "company_id": str(payload.company_id),
            "producer": payload.producer,
            "external_ref": payload.external_ref,
            "version": version,
            "model": payload.model,
        },
        result={
            "agent_run_id": run.id,
            "artifact_digest": artifact_digest,
            "artifact_size": artifact_size,
        },
        decision_signature=None,
        cost_tokens=0,
    )
    run.audit_log_id = audit_log.id
    session.add(run)
    session.commit()
    session.refresh(run)
    return run, True


# The Verifier's own failure (sprint 6, issue #782): a check that raised left
# the run with no verification, and the delivery gate, finding none, let the
# delivery through to review. The run is recorded unverifiable instead, with
# the error, and the gate holds the task as a platform problem.
VERIFIER_CHECK = "verification"
VERIFIER_ERROR = "verifier_error"


def record_verification_failure(
    session: Session, run_id: int, evidence: dict | None, error: BaseException
) -> Verification | None:
    """An ``unverifiable`` verification of *run_id* naming *error*, so a run
    the Verifier could not judge is never read as unjudged. ``None`` when the
    run is gone."""
    run = session.get(AgentRun, run_id)
    if run is None:
        return None
    observation = (
        f"the Verifier raised {type(error).__name__}: {error}"[:500]
        + " (a platform error, not the delivery's)"
    )
    check = {
        "name": VERIFIER_CHECK,
        "outcome": "unverifiable",
        "cause": VERIFIER_ERROR,
        "observation": observation,
    }
    verification = Verification(
        company_id=run.company_id,
        agent_run_id=run.id,
        verdict="unverifiable",
        checks=[check],
        evidence=dict(evidence) if isinstance(evidence, dict) else {},
        evidence_origin=dict(evidence_origin.PLATFORM),
    )
    run.status = "unverifiable"
    session.add(verification)
    session.add(run)
    session.commit()
    session.refresh(verification)
    return verification
