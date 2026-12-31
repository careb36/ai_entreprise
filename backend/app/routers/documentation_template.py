"""A company's documentation template (issue #694; ``project_docs/doc_template.py``,
``project_docs/template_store.py``).

- ``GET /v1/companies/{id}/documentation/template`` the version in force, the recent versions and what a template may set (Viewer)
- ``PUT /v1/companies/{id}/documentation/template`` set it, or ``null`` to turn it off (Owner; audited ``documentation_template_set``)
- ``POST /v1/companies/{id}/documentation/template/logo`` upload a logo, re-encoded by the backend; answers its sha256 (Owner; audited ``documentation_logo_uploaded``)
- ``GET /v1/companies/{id}/documentation/template/logo/{sha256}`` the re-encoded PNG (Viewer)

As ``/v1/companies/{id}/run_window``: any member reads it, only an Owner
writes it (403 otherwise), and the audit row names the account (``user_id``,
and ``token_id`` when an Owner's API token made the change). The template is
data checked against a closed schema; the backend computes its sha256. A
template changes how an export looks, never what a document says, and every
export's manifest names the version and digest it was drawn with.
"""

from __future__ import annotations

import base64
import binascii
from typing import Any

from auth_policy import current_user_if_required, require_company_role
from database import get_session
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from models import Company, User
from pydantic import Field
from schemas import RequestModel
from services.contracts import refusals
from services.planning.project_docs import doc_logo, doc_template, logo_store
from services.planning.project_docs import template_store as store
from services.platform import sod
from sqlmodel import Session

router = APIRouter(prefix="/v1", tags=["Company"])

# Base64 of the largest upload ``doc_logo`` accepts, with room for padding.
_BASE64_LIMIT = (doc_logo.MAX_UPLOAD_BYTES + 2) // 3 * 4 + 4


class TemplateRequest(RequestModel):
    """``{"template": {...}}``, or ``{"template": null}`` to turn it off.

    The field is required (no default): an empty body or a misspelt key is a
    422, never a silent ``null`` that turns the company's template off.
    """

    template: dict[str, Any] | None
    # The ``edit_tag`` the form opened with; omitted, the last save wins.
    made_from: str | None = Field(default=None, max_length=64)


def _schema() -> dict[str, Any]:
    return {
        "version": doc_template.SCHEMA_VERSION,
        "fields": list(doc_template.FIELDS),
        "defaults": doc_template.DEFAULTS,
        "page_sizes": list(doc_template.PAGE_SIZES),
        "fonts": list(doc_template.FONTS),
        "header_placeholders": list(doc_template.HEADER_PLACEHOLDERS),
        "reference_placeholders": list(doc_template.REFERENCE_PLACEHOLDERS),
        "min_contrast": doc_template.MIN_CONTRAST,
        "logo": {
            "formats": list(doc_logo.FORMATS),
            "max_upload_bytes": doc_logo.MAX_UPLOAD_BYTES,
            "max_source_side": doc_logo.MAX_SOURCE_SIDE,
            "box_mm": list(doc_logo.BOX_MM),
            "available": doc_logo.unavailable_reason() is None,
        },
    }


def _state(session: Session, company_id: int) -> dict[str, Any]:
    found = store.current(session, company_id)
    return {
        "current": found.as_dict() if found else None,
        "edit_tag": store.edit_tag(session, company_id),
        "history": [v.as_dict() for v in store.history(session, company_id)],
        "schema": _schema(),
    }


@router.get("/companies/{company_id}/documentation/template")
def get_documentation_template(
    company_id: int,
    session: Session = Depends(get_session),  # noqa: B008 - FastAPI dependency marker.
    user: User | None = Depends(current_user_if_required),  # noqa: B008 - FastAPI dependency marker.
):
    """The template in force, the recent versions, and what a template may set."""
    require_company_role(session, user, company_id, "Viewer")
    return _state(session, company_id)


@router.put("/companies/{company_id}/documentation/template")
def put_documentation_template(
    company_id: int,
    payload: TemplateRequest,
    session: Session = Depends(get_session),  # noqa: B008 - FastAPI dependency marker.
    user: User | None = Depends(current_user_if_required),  # noqa: B008 - FastAPI dependency marker.
):
    """Set the company's template, or turn it off with ``null`` (Owner; audited).

    409 (``edited_meanwhile``) when the template in force is not the one
    ``made_from`` names."""
    require_company_role(session, user, company_id, "Owner")
    company = session.get(Company, company_id)
    if company is None:
        raise HTTPException(status_code=404, detail=refusals.say("company_not_found"))
    actor = sod.actor_of(session, user)
    try:
        store.set_template(
            session,
            company_id,
            payload.template,
            by=(getattr(actor, "label", "") or "") or "A person",
            user_id=getattr(actor, "user_id", None),
            token_id=getattr(actor, "token_id", None),
            # Pinned in the version: exports never read the live name.
            project=company.company_name or "",
            made_from=payload.made_from,
        )
    except store.EditedMeanwhile as exc:
        raise HTTPException(status_code=409, detail=refusals.body(exc.args[0])) from exc
    except doc_template.InvalidTemplate as exc:
        raise HTTPException(status_code=422, detail=refusals.of(exc)) from exc
    return _state(session, company_id)


class LogoRequest(RequestModel):
    """``{"image_base64": "..."}``: a PNG or JPEG, base64 encoded.

    The bytes are decoded, checked and re-encoded by the backend
    (``doc_logo.reencode``); no name, content type or digest is read from
    the request.
    """

    image_base64: str = Field(max_length=_BASE64_LIMIT)


def _logo_state(row: Any) -> dict[str, Any]:
    return {
        "sha256": row.sha256,
        "media_type": row.media_type,
        "width": row.width,
        "height": row.height,
        "bytes": len(row.data),
        "uploaded_by": row.uploaded_by,
        "uploaded_at": row.created_at.isoformat() if row.created_at else None,
    }


@router.post("/companies/{company_id}/documentation/template/logo")
def upload_documentation_logo(
    company_id: int,
    payload: LogoRequest,
    session: Session = Depends(get_session),  # noqa: B008 - FastAPI dependency marker.
    user: User | None = Depends(current_user_if_required),  # noqa: B008 - FastAPI dependency marker.
):
    """Re-encode an uploaded logo and keep it (Owner; audited ``documentation_logo_uploaded``).

    The answer names the sha256 the backend computed over the re-encoded PNG;
    a template names the logo by it.
    """
    require_company_role(session, user, company_id, "Owner")
    if session.get(Company, company_id) is None:
        raise HTTPException(status_code=404, detail=refusals.say("company_not_found"))
    reason = doc_logo.unavailable_reason()
    if reason is not None:
        raise HTTPException(status_code=503, detail=reason)
    try:
        raw = base64.b64decode(payload.image_base64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(
            status_code=422, detail=refusals.say("logo_not_base64")
        ) from exc
    try:
        logo = doc_logo.reencode(raw)
    except doc_logo.InvalidLogo as exc:
        raise HTTPException(status_code=422, detail=refusals.of(exc)) from exc
    actor = sod.actor_of(session, user)
    row = logo_store.save(
        session,
        company_id,
        logo,
        by=(getattr(actor, "label", "") or "") or "A person",
        user_id=getattr(actor, "user_id", None),
        token_id=getattr(actor, "token_id", None),
    )
    return _logo_state(row)


@router.get("/companies/{company_id}/documentation/template/logo/{sha256}")
def get_documentation_logo(
    company_id: int,
    sha256: str,
    session: Session = Depends(get_session),  # noqa: B008 - FastAPI dependency marker.
    user: User | None = Depends(current_user_if_required),  # noqa: B008 - FastAPI dependency marker.
):
    """The re-encoded PNG kept under *sha256*, while its bytes still hash to it (Viewer)."""
    require_company_role(session, user, company_id, "Viewer")
    png = logo_store.verified_png(session, company_id, sha256)
    if png is None:
        raise HTTPException(status_code=404, detail=refusals.say("logo_not_found"))
    return Response(
        png,
        media_type=doc_logo.MEDIA_TYPE,
        headers={
            "X-Content-SHA256": sha256,
            "Content-Disposition": f'inline; filename="logo-{sha256[:12]}.png"',
            "Cache-Control": "private, max-age=86400, immutable",
        },
    )
