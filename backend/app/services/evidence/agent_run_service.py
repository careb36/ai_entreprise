import hashlib
import json
from uuid import UUID

from models.agent_run import AgentRun, Verification
from schemas import AgentRunCreate
from sqlmodel import Session, select

from services.evidence import evidence_origin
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


def ingest_agent_run(
    session: Session, payload: AgentRunCreate
) -> tuple[AgentRun, bool]:
    artifact_size = len(payload.artifact.encode("utf-8"))
    if artifact_size > MAX_ARTIFACT_SIZE_BYTES:
        raise ArtifactTooLargeError("artifact exceeds the 2 MiB limit")

    artifact_digest = hashlib.sha256(payload.artifact.encode("utf-8")).hexdigest()
    latest = session.exec(
        select(AgentRun)
        .where(
            AgentRun.company_id == payload.company_id,
            AgentRun.external_ref == payload.external_ref,
        )
        .order_by(AgentRun.version.desc())
    ).first()

    if latest is not None:
        claims_match = json.dumps(latest.claims, sort_keys=True) == json.dumps(
            payload.claims, sort_keys=True
        )
        if latest.artifact_digest == artifact_digest and claims_match:
            return latest, False
        version = latest.version + 1
    else:
        version = 1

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
