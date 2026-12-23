"""Anchors of a company's audit chain outside the factory (issue #542).

``docs/archive/design/AUDIT_ANCHORS.md``.

- ``GET /v1/audit/anchors`` (Viewer): which anchors cover which range of the
  chain, the tail none covers, and every anchor that no longer matches.
- ``POST /v1/audit/anchors`` (Manager): anchor the head now, with each kind
  the Owner configured.
- ``GET /v1/audit/anchors/settings`` (Manager) and ``PUT`` (Owner, a person,
  not a token; audited): cadence, webhook, timestamping authority, customer
  keys, the git tag at sprint close.
- ``GET /v1/audit/anchors/statement`` (Viewer): the head's statement, for the
  customer's own job to sign with its private key.
- ``POST /v1/audit/anchors/signature`` (Viewer): that signature, stored once
  it verifies with an active customer key (audited).
- ``GET /v1/audit/anchors/{id}/export`` (Viewer): the statement and its proof
  (token, certificate, signature or the tag object), to verify outside the
  factory.
- ``GET /v1/audit/checkpoints`` (Viewer) and ``POST`` (Owner, a person, not
  a token; audited): where the live chain starts once older rows are
  archived, taken from a verified anchor (issue #872).
"""

from datetime import UTC, datetime

from auth_policy import (
    current_user_if_required,
    require_authenticated,
    require_company_role,
)
from database import get_session
from fastapi import APIRouter, Depends, HTTPException, Query
from models import AuditAnchor, User
from schemas import RequestModel
from services.contracts import refusals
from services.integrations import anchor_settings, anchoring
from services.platform import audit_anchors, audit_checkpoints
from services.platform.agent_service import AgentService
from sqlmodel import Session

router = APIRouter(prefix="/v1", tags=["Agents"])


class TsaAuthorityRequest(RequestModel):
    url: str
    cert_pem: str


class AnchorSettingsRequest(RequestModel):
    enabled: bool | None = None
    cadence_minutes: int | None = None
    publish_webhook: bool | None = None
    tsa_url: str | None = None
    tsa_cert_pem: str | None = None
    add_public_key: str | None = None
    retire_fingerprint: str | None = None
    git_tag: bool | None = None
    add_tsa_authority: TsaAuthorityRequest | None = None
    retire_tsa_authority: str | None = None
    quorum: int | None = None


class CheckpointRequest(RequestModel):
    anchor_id: int


class CustomerSignatureRequest(RequestModel):
    seq: int
    chain_hash: str
    anchored_at: datetime
    signature: str


def _actor(user: User | None) -> str:
    if user is None:
        return "anonymous"
    # An API token's caller already reads ``api-token:<id>``.
    return user.email if user.email.startswith("api-token:") else f"human:{user.email}"


def _audit(session: Session, company_id: int, user: User | None, action: str, **result):
    AgentService().audit_interaction(
        session=session,
        company_id=company_id,
        interaction_id=f"audit-anchors:{company_id}",
        agent_id=_actor(user),
        action=action,
        details={"company_id": company_id},
        result=result,
        decision_signature=None,
        cost_tokens=0,
    )


@router.get("/audit/anchors")
def get_anchor_coverage(
    company_id: int = Query(...),
    session: Session = Depends(get_session),  # noqa: B008 - FastAPI dependency marker.
    user: User | None = Depends(current_user_if_required),  # noqa: B008 - FastAPI dependency marker.
):
    require_authenticated(user)
    require_company_role(session, user, company_id, "Viewer")
    return audit_anchors.coverage(session, company_id)


@router.post("/audit/anchors")
def take_anchor(
    company_id: int = Query(...),
    session: Session = Depends(get_session),  # noqa: B008 - FastAPI dependency marker.
    user: User | None = Depends(current_user_if_required),  # noqa: B008 - FastAPI dependency marker.
):
    require_authenticated(user)
    require_company_role(session, user, company_id, "Manager")
    created = anchoring.take(
        session, company_id, "on_demand", requested_by=_actor(user)
    )
    session.commit()
    return {
        "company_id": company_id,
        "queued": [{"id": a.id, "kind": a.kind, "seq": a.chain_seq} for a in created],
        "coverage": audit_anchors.coverage(session, company_id),
    }


@router.get("/audit/anchors/settings")
def get_anchor_settings(
    company_id: int = Query(...),
    session: Session = Depends(get_session),  # noqa: B008 - FastAPI dependency marker.
    user: User | None = Depends(current_user_if_required),  # noqa: B008 - FastAPI dependency marker.
):
    require_authenticated(user)
    require_company_role(session, user, company_id, "Manager")
    return anchor_settings.describe(session, company_id)


@router.put("/audit/anchors/settings")
def put_anchor_settings(
    req: AnchorSettingsRequest,
    company_id: int = Query(...),
    session: Session = Depends(get_session),  # noqa: B008 - FastAPI dependency marker.
    user: User | None = Depends(current_user_if_required),  # noqa: B008 - FastAPI dependency marker.
):
    # The settings choose who the factory's record is checked by: an Owner, in person.
    if user is None:
        raise HTTPException(status_code=401, detail=refusals.say("not_authenticated"))
    if getattr(user, "_api_token_company_id", None) is not None:
        raise HTTPException(
            status_code=403,
            detail=refusals.say("anchor_settings_person_only"),
        )
    require_company_role(session, user, company_id, "Owner")
    changes = req.model_dump(exclude_unset=True)
    try:
        anchor_settings.save(session, company_id, changes, updated_by=_actor(user))
    except anchor_settings.InvalidAnchorSettings as exc:
        raise HTTPException(status_code=422, detail=refusals.of(exc)) from exc
    described = anchor_settings.describe(session, company_id)
    _audit(
        session,
        company_id,
        user,
        "audit_anchor_settings_changed",
        changed=sorted(changes),
        enabled=described["enabled"],
        cadence_minutes=described["cadence_minutes"],
        publish_webhook=described["publish_webhook"],
        git_tag=described["git_tag"],
        tsa_url=described["tsa_url"],
        tsa_cert_sha256=described["tsa_cert_sha256"],
        tsa_authorities=[
            {"cert_sha256": a["cert_sha256"], "retired_at": a["retired_at"]}
            for a in described["tsa_authorities"]
        ],
        quorum=described["quorum"],
        customer_keys=[
            {"fingerprint": k["fingerprint"], "retired_at": k["retired_at"]}
            for k in described["customer_keys"]
        ],
    )
    return described


@router.get("/audit/anchors/statement")
def get_head_statement(
    company_id: int = Query(...),
    session: Session = Depends(get_session),  # noqa: B008 - FastAPI dependency marker.
    user: User | None = Depends(current_user_if_required),  # noqa: B008 - FastAPI dependency marker.
):
    require_authenticated(user)
    require_company_role(session, user, company_id, "Viewer")
    at = audit_anchors.head(session, company_id)
    if at is None:
        raise HTTPException(status_code=404, detail=refusals.say("chain_empty"))
    anchored_at = audit_anchors.as_utc(datetime.now(UTC))
    data = audit_anchors.statement(company_id, at[0], at[1], anchored_at)
    return {
        "company_id": company_id,
        "seq": at[0],
        "chain_hash": at[1],
        "anchored_at": anchored_at.isoformat(),
        "statement": data.decode("utf-8"),
    }


@router.post("/audit/anchors/signature")
def post_customer_signature(
    req: CustomerSignatureRequest,
    company_id: int = Query(...),
    session: Session = Depends(get_session),  # noqa: B008 - FastAPI dependency marker.
    user: User | None = Depends(current_user_if_required),  # noqa: B008 - FastAPI dependency marker.
):
    require_authenticated(user)
    require_company_role(session, user, company_id, "Viewer")
    try:
        anchor = audit_anchors.record_customer_signature(
            session,
            company_id,
            seq=req.seq,
            chain_hash=req.chain_hash,
            anchored_at=req.anchored_at,
            signature=req.signature,
            requested_by=_actor(user),
        )
    except audit_anchors.InvalidAnchor as exc:
        session.rollback()
        raise HTTPException(status_code=422, detail=refusals.of(exc)) from exc
    session.flush()
    anchor_id, seq, fingerprint = anchor.id, anchor.chain_seq, anchor.key_fingerprint
    _audit(
        session,
        company_id,
        user,
        "audit_anchor_customer_signature",
        anchor_id=anchor_id,
        seq=seq,
        key_fingerprint=fingerprint,
    )
    return {"id": anchor_id, "kind": "customer_key", "seq": seq, "status": "verified"}


@router.get("/audit/anchors/{anchor_id}/export")
def export_anchor(
    anchor_id: int,
    company_id: int = Query(...),
    session: Session = Depends(get_session),  # noqa: B008 - FastAPI dependency marker.
    user: User | None = Depends(current_user_if_required),  # noqa: B008 - FastAPI dependency marker.
):
    require_authenticated(user)
    require_company_role(session, user, company_id, "Viewer")
    anchor = session.get(AuditAnchor, anchor_id)
    if anchor is None or anchor.company_id != company_id:
        raise HTTPException(status_code=404, detail=refusals.say("anchor_not_found"))
    return audit_anchors.export(session, anchor)


@router.get("/audit/checkpoints")
def get_checkpoints(
    company_id: int = Query(...),
    session: Session = Depends(get_session),  # noqa: B008 - FastAPI dependency marker.
    user: User | None = Depends(current_user_if_required),  # noqa: B008 - FastAPI dependency marker.
):
    require_authenticated(user)
    require_company_role(session, user, company_id, "Viewer")
    return {
        "company_id": company_id,
        "checkpoints": audit_checkpoints.listing(session, company_id),
    }


@router.post("/audit/checkpoints")
def post_checkpoint(
    req: CheckpointRequest,
    company_id: int = Query(...),
    session: Session = Depends(get_session),  # noqa: B008 - FastAPI dependency marker.
    user: User | None = Depends(current_user_if_required),  # noqa: B008 - FastAPI dependency marker.
):
    # Where the live chain starts once older rows are archived: an Owner, in person.
    if user is None:
        raise HTTPException(status_code=401, detail=refusals.say("not_authenticated"))
    if getattr(user, "_api_token_company_id", None) is not None:
        raise HTTPException(
            status_code=403,
            detail=refusals.say("checkpoint_person_only"),
        )
    require_company_role(session, user, company_id, "Owner")
    try:
        checkpoint = audit_checkpoints.create(
            session, company_id, req.anchor_id, created_by=_actor(user)
        )
    except audit_checkpoints.InvalidCheckpoint as exc:
        session.rollback()
        raise HTTPException(status_code=422, detail=refusals.of(exc)) from exc
    described = audit_checkpoints.describe(session, checkpoint)
    _audit(
        session,
        company_id,
        user,
        "audit_chain_checkpointed",
        checkpoint_id=described["id"],
        seq=described["seq"],
        chain_hash=described["chain_hash"],
        anchor_id=described["anchor_id"],
        anchor_kind=described["anchor_kind"],
        authority=described["authority"],
        verified_rows=described["verified_rows"],
    )
    return described
