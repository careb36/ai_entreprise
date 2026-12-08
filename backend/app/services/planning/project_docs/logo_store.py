"""A company's uploaded logos for the documentation export (issue #694).

The image is re-encoded by ``doc_logo.reencode`` before it reaches here; this
module keeps the result as a ``DocumentationLogo`` row (company, the sha256
the backend computed, the PNG, its size, who uploaded it) and records the
upload in the company's audit chain (``AUDIT_ACTION``), so the digest of
every logo a template can name is in the chained log.

- **Content-addressed and never edited.** One row per company and digest;
  uploading the same image again returns the row already there and records
  nothing. A template version names a logo by digest, so an export drawn
  with a version always draws the same bytes.
- **Recomputed on read.** ``verified_png`` hashes the stored bytes again and
  answers None when they no longer match the digest they are kept under: a
  stored digest is never taken as the truth.
- **Serialized writes.** ``save`` takes a per-company transaction lock
  (``locks.in_transaction``) before it looks for the digest, so two Owners
  uploading the same image at once get one row.

Only an Owner uploads (the router checks the role); a logo is never read from
the repository, a producer or an agent.
"""

from __future__ import annotations

import hashlib

from models import DocumentationLogo
from sqlmodel import Session, select

from services.planning.project_docs import doc_logo
from services.platform import locks
from services.platform.agent_service import AgentService

AUDIT_ACTION = "documentation_logo_uploaded"
LOCK = "documentation_logo"


def stored(session: Session, company_id: int, sha256: str) -> DocumentationLogo | None:
    """The company's logo kept under *sha256*, unchecked; None if there is none."""
    if not doc_logo.SHA256.match(sha256 or ""):
        return None
    return session.exec(
        select(DocumentationLogo).where(
            DocumentationLogo.company_id == company_id,
            DocumentationLogo.sha256 == sha256,
        )
    ).first()


def verified_png(session: Session, company_id: int, sha256: str) -> bytes | None:
    """The PNG kept under *sha256*, only if its bytes still hash to it."""
    row = stored(session, company_id, sha256)
    if row is None or hashlib.sha256(row.data).hexdigest() != sha256:
        return None
    return bytes(row.data)


def save(
    session: Session,
    company_id: int,
    logo: doc_logo.Logo,
    *,
    by: str,
    user_id: int | None,
    token_id: int | None,
) -> DocumentationLogo:
    """Keep *logo* for the company and audit the upload; the same image twice is one row."""
    # The digest is the backend's own, over the bytes it will store.
    sha256 = hashlib.sha256(logo.png).hexdigest()
    locks.in_transaction(session, LOCK, company_id)
    before = stored(session, company_id, sha256)
    if before is not None:
        return before
    row = DocumentationLogo(
        company_id=company_id,
        sha256=sha256,
        data=logo.png,
        media_type=doc_logo.MEDIA_TYPE,
        width=logo.width,
        height=logo.height,
        uploaded_by=by,
        uploaded_by_user_id=user_id,
        token_id=token_id,
    )
    session.add(row)
    session.flush()
    # Committed with the row: the upload and its record are one step.
    AgentService().audit_interaction(
        session=session,
        company_id=company_id,
        interaction_id=f"company:{company_id}:documentation_logo",
        agent_id=f"human:{by}",
        action=AUDIT_ACTION,
        details={
            "company_id": str(company_id),
            "sha256": sha256,
            "bytes": len(logo.png),
            "width": logo.width,
            "height": logo.height,
            "media_type": doc_logo.MEDIA_TYPE,
            "user_id": user_id,
            "token_id": token_id,
        },
        result={"logo_id": row.id},
        decision_signature=None,
        cost_tokens=0,
    )
    session.refresh(row)
    return row
