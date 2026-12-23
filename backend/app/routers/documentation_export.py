"""Documentation export router — a stored pack as DOCX or PDF, and the export's manifest.

Endpoints (issue #694, phase 4 of ``docs/archive/design/PROJECT_DOCUMENTATION.md``):
- ``GET /v1/documentation/exports``                              — which formats this deployment can produce (any signed-in caller).
- ``GET /v1/documentation/{pack_id}/export/{fmt}``          — download the pack as ``docx`` or ``pdf`` (Viewer).
- ``GET /v1/documentation/{pack_id}/export/{fmt}/manifest`` — the signed manifest of that export (Viewer).

The export is rendered from the stored pack only (``project_docs/export.py``):
no field of the request reaches the document. It runs in a thread, since
laying out a PDF takes seconds. The download carries the sha256 the backend
computed over the bytes it sends (``X-Content-SHA256``); the export's manifest
lists the same digest beside the pack's files, signed like the pack's own
manifest, with the audit chain's record of the pack. A renderer whose library
is missing answers 503 with its reason; nothing else stops working.

The company's documentation template in force (``project_docs/template_store.py``,
set by an Owner at ``/v1/companies/{id}/documentation/template``) draws the
export; the export's manifest names its version and sha256 and the fields the
format leaves out. A template never reaches a document's text.

**The file and its manifest name the same inputs.** An export is a function
of the stored pack and one template version (``template_store``): the
version holds the template and the ``{project}`` value it pinned, and a
stored version never changes. The download says which version drew it
(``X-Template-Version``, ``0`` for none) and both routes take
``?template_version=<n>`` (``0`` for none) to name one; without it they use
the version in force. So a client asks for the manifest with the version its
download named, and a template saved or a company renamed in between cannot
make the manifest sign other bytes. A version that does not exist, or whose
stored digest no longer matches, is a 404. A version naming a logo draws the
PNG kept under that sha256 (``logo_store``) only once its bytes hash to it
again; otherwise the export is a 409. The manifest lists the logo's sha256,
hashed over the bytes drawn.
"""

import asyncio
import json

from auth_policy import current_user_if_required
from database import get_session
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from models import User
from off_loop import on_loop
from services.contracts import refusals
from services.planning.project_docs import export as exports
from services.planning.project_docs import logo_store, template_store
from services.planning.project_docs import pack_manifest as manifests
from sqlmodel import Session

from routers.documentation import _load

router = APIRouter(tags=["Core"])

# One render at a time per event loop, of the many a burst of downloads asks for;
# the requests that wait are bounded by the database slots (``request_database``).
_RENDERS: dict[asyncio.AbstractEventLoop, asyncio.Semaphore] = {}


def _renders() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    if loop not in _RENDERS:
        _RENDERS.clear()
        _RENDERS[loop] = asyncio.Semaphore(1)
    return _RENDERS[loop]


def _template(
    session: Session, company_id: int, pinned: int | None
) -> exports.Template | None:
    """The version *pinned* names (``0``: none), or the one in force."""
    if pinned is None:
        found = template_store.current(session, company_id)
    elif pinned == 0:
        return None
    else:
        found = template_store.by_version(session, company_id, pinned)
        if found is None:
            raise HTTPException(
                status_code=404, detail=refusals.say("template_version_not_found")
            )
    if found is None or found.template is None:
        return None
    logo = None
    if found.template.get("logo"):
        # Hashed again over the stored bytes: never drawn on the stored digest.
        logo = logo_store.verified_png(session, company_id, found.template["logo"])
        if logo is None:
            raise HTTPException(
                status_code=409,
                detail=refusals.say("template_logo_missing"),
            )
    return exports.Template(
        found.version, found.template, found.sha256, project=found.project, logo=logo
    )


async def _export(pack, fmt: str, template: exports.Template | None) -> exports.Export:
    async with _renders():
        return await asyncio.to_thread(exports.export, pack, fmt, template)


def _render(session: Session, pack, fmt: str, pinned: int | None) -> exports.Export:
    # Checked after the role, like a document key: an outsider learns nothing.
    if fmt not in exports.FORMATS:
        raise HTTPException(status_code=404, detail="No such export format")
    template = _template(session, pack.company_id, pinned)
    try:
        return on_loop(_export, pack, fmt, template)
    except exports.ExportUnavailable as exc:
        raise HTTPException(
            status_code=503,
            detail=refusals.say(
                "export_unavailable", format=fmt.upper(), reason=exc.reason
            ),
        ) from exc


@router.get("/v1/documentation/exports")
def export_formats(
    user: User | None = Depends(current_user_if_required),  # noqa: B008 - FastAPI dependency marker.
):
    """Which export formats this deployment can produce, and why one cannot."""
    return {"formats": exports.availability()}


@router.get("/v1/documentation/{pack_id}/export/{fmt}")
def download_export(
    pack_id: int,
    fmt: str,
    template_version: int | None = Query(default=None, ge=0),
    session: Session = Depends(get_session),  # noqa: B008 - FastAPI dependency marker.
    user: User | None = Depends(current_user_if_required),  # noqa: B008 - FastAPI dependency marker.
):
    """The stored pack as one DOCX or PDF file, with the sha256 of its bytes."""
    pack, _ = _load(session, user, pack_id, "Viewer")
    rendered = _render(session, pack, fmt, template_version)
    return Response(
        rendered.data,
        media_type=rendered.media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{rendered.file_name}"',
            "X-Content-SHA256": rendered.sha256,
            "X-Template-Version": str(
                rendered.template.version if rendered.template else 0
            ),
        },
    )


@router.get("/v1/documentation/{pack_id}/export/{fmt}/manifest")
def export_manifest(
    pack_id: int,
    fmt: str,
    template_version: int | None = Query(default=None, ge=0),
    session: Session = Depends(get_session),  # noqa: B008 - FastAPI dependency marker.
    user: User | None = Depends(current_user_if_required),  # noqa: B008 - FastAPI dependency marker.
):
    """The export's manifest: the pack's files and the export's sha256, signed.

    Pass the ``template_version`` the download named to get that file's manifest.
    """
    pack, _ = _load(session, user, pack_id, "Viewer")
    rendered = _render(session, pack, fmt, template_version)
    template = rendered.template
    built = manifests.build_export(
        pack,
        fmt=fmt,
        file_name=rendered.file_name,
        data=rendered.data,
        renderer=rendered.renderer,
        conformance=rendered.conformance,
        template=(
            {
                "version": template.version,
                "sha256": template.sha256,
                "project": template.project,
                "not_applied": rendered.not_applied or [],
                "logo": template.logo,
            }
            if template
            else None
        ),
    )
    body = {
        "manifest": built,
        "manifest_sha256": manifests.digest(built),
        "signature": manifests.sign(built),
        "audit": manifests.audit_record(session, pack, built["pack_manifest_sha256"]),
    }
    return Response(
        json.dumps(body, ensure_ascii=False, indent=2),
        media_type="application/json",
        headers={
            "Content-Disposition": (
                f'attachment; filename="{rendered.file_name}.manifest.json"'
            )
        },
    )
