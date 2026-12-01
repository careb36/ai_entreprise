"""A company's documentation template (issue #694; ``project_docs/doc_template.py``,
``project_docs/template_store.py``).

- ``GET /v1/companies/{id}/documentation/template`` the version in force, the recent versions and what a template may set (Viewer)
- ``PUT /v1/companies/{id}/documentation/template`` set it, or ``null`` to turn it off (Owner; audited ``documentation_template_set``)

As ``/v1/companies/{id}/run_window``: any member reads it, only an Owner
writes it (403 otherwise), and the audit row names the account (``user_id``,
and ``token_id`` when an Owner's API token made the change). The template is
data checked against a closed schema; the backend computes its sha256. A
template changes how an export looks, never what a document says, and every
export's manifest names the version and digest it was drawn with.
"""

from __future__ import annotations

from typing import Any

from auth_policy import current_user_if_required, require_company_role
from database import get_session
from fastapi import APIRouter, Depends, HTTPException
from models import Company, User
from schemas import RequestModel
from services.planning.project_docs import doc_template
from services.planning.project_docs import template_store as store
from services.platform import sod
from sqlmodel import Session

router = APIRouter(prefix="/v1", tags=["Company"])


class TemplateRequest(RequestModel):
    """``{"template": {...}}``, or ``{"template": null}`` to turn it off.

    The field is required (no default): an empty body or a misspelt key is a
    422, never a silent ``null`` that turns the company's template off.
    """

    template: dict[str, Any] | None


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
    }


def _state(session: Session, company_id: int) -> dict[str, Any]:
    found = store.current(session, company_id)
    return {
        "current": found.as_dict() if found else None,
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
    """Set the company's template, or turn it off with ``null`` (Owner; audited)."""
    require_company_role(session, user, company_id, "Owner")
    company = session.get(Company, company_id)
    if company is None:
        raise HTTPException(status_code=404, detail="Company not found")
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
        )
    except doc_template.InvalidTemplate as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return _state(session, company_id)
