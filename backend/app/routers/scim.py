"""
SCIM 2.0 router — an identity provider deprovisions and provisions people (issue #717).

Base URL, one per SSO connection: ``/v1/scim/v2/{connection_id}`` (RFC 7644 §3).

- ``GET    …/ServiceProviderConfig`` — what is supported (RFC 7643 §5).
- ``GET    …/Users``                 — ``filter=userName eq "…"`` (or
  ``externalId``, ``id``), ``startIndex``, ``count``.
- ``POST   …/Users``                 — provision a member (auto-join on, a
  DNS-verified domain, the default role, never Owner).
- ``GET    …/Users/{id}``            — one User.
- ``PUT    …/Users/{id}``            — replace: ``active``, ``externalId``.
- ``PATCH  …/Users/{id}``            — ``active: false`` deprovisions.
- ``DELETE …/Users/{id}``            — deprovision and forget the resource.

Authentication is the connection's own SCIM bearer token
(``services/platform/scim_tokens.py``), never a person's session or an API
token, and never another connection's: a token is good only under the path
of the connection it was issued for. Every answer is ``application/scim+json``
with RFC 7644 §3.12 errors. Rate-limited per client address
(``SCIM_RATE_LIMIT``). The body is read here as bytes, so the audit row
records the sha256 of exactly what was received (the platform's
observation; the provider's word is never a hash). Design and threat model:
``docs/design/scim.md``.
"""

import hashlib
from typing import Any

from config import settings
from database import get_session
from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse
from models import ScimUser, User
from security import limiter
from services.platform import scim_directory, scim_tokens, scim_users
from services.platform import scim_protocol as wire
from services.platform.scim_protocol import ScimError
from sqlmodel import Session

router = APIRouter(prefix="/v1/scim/v2", tags=["SCIM"])
USER_ROUTE = "scim_get_user"


def _rate_limit() -> str:
    return settings.SCIM_RATE_LIMIT


def _answer(body: Any, status: int = 200, headers: dict | None = None) -> Response:
    return JSONResponse(
        body,
        status_code=status,
        media_type=wire.MEDIA_TYPE,
        headers={"Cache-Control": "no-store", **(headers or {})},
    )


def _error(exc: ScimError) -> Response:
    headers = {"WWW-Authenticate": "Bearer"} if exc.status == 401 else None
    return _answer(exc.body(), exc.status, headers)


def _authenticated(session: Session, connection_id: int, request: Request):
    found = scim_tokens.authenticate(
        session, connection_id, request.headers.get("Authorization")
    )
    if found is None:
        raise ScimError(
            401, "a valid SCIM bearer token for this connection is required"
        )
    return found


async def _read_body(request: Request) -> bytes | ScimError:
    """The body, bounded, or why it is refused. A dependency declared before
    the session: a body that arrives slowly holds no database slot
    (``request_database``). The refusal waits for the token's check."""
    try:
        return await _bounded_body(request)
    except ScimError as exc:
        return exc


async def _bounded_body(request: Request) -> bytes:
    declared = request.headers.get("Content-Length")
    if declared and declared.isdigit() and int(declared) > wire.MAX_BODY_BYTES:
        raise ScimError(413, f"the body exceeds {wire.MAX_BODY_BYTES} bytes")
    # Read in chunks and stop past the cap, so a body with no (or a false)
    # Content-Length is never held whole in memory.
    chunks, size = [], 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > wire.MAX_BODY_BYTES:
            raise ScimError(413, f"the body exceeds {wire.MAX_BODY_BYTES} bytes")
        chunks.append(chunk)
    return b"".join(chunks)


def _observed(
    request: Request, body: bytes | ScimError
) -> tuple[bytes, dict[str, Any]]:
    """The body and what the platform observed of the request."""
    if isinstance(body, ScimError):
        raise body
    return body, {
        "method": request.method,
        "path": request.url.path,
        "sha256": hashlib.sha256(body).hexdigest(),
        "bytes": len(body),
    }


def _user(
    session: Session, conn, row: ScimUser, user: User, request: Request
) -> dict[str, Any]:
    location = str(
        request.url_for(USER_ROUTE, connection_id=conn.id, scim_id=row.scim_id)
    )
    return wire.render_user(
        scim_id=row.scim_id,
        email=user.email,
        full_name=user.full_name,
        external_id=row.external_id,
        active=scim_directory.is_active(session, conn, user.id),
        version=row.version,
        created=row.created_at.isoformat() if row.created_at else None,
        modified=row.updated_at.isoformat() if row.updated_at else None,
        location=location,
    )


def _with_etag(body: dict[str, Any], status: int = 200) -> Response:
    headers = {"ETag": body["meta"]["version"]}
    if status == 201:
        headers["Location"] = body["meta"]["location"]
    return _answer(body, status, headers)


@router.get("/{connection_id}/ServiceProviderConfig")
@limiter.limit(_rate_limit)
def service_provider_config(
    request: Request,
    connection_id: int,
    session: Session = Depends(get_session),  # noqa: B008 - FastAPI dependency marker.
):
    try:
        _authenticated(session, connection_id, request)
    except ScimError as exc:
        return _error(exc)
    return _answer(wire.service_provider_config())


@router.get("/{connection_id}/Users")
@limiter.limit(_rate_limit)
def list_users(
    request: Request,
    connection_id: int,
    filter: str | None = None,
    startIndex: int | None = None,
    count: int | None = None,
    session: Session = Depends(get_session),  # noqa: B008 - FastAPI dependency marker.
):
    try:
        conn, _ = _authenticated(session, connection_id, request)
        wanted = wire.parse_filter(filter)
    except ScimError as exc:
        return _error(exc)
    start, size = wire.page(startIndex, count)
    total, chosen = scim_directory.page(session, conn, wanted, start, size)
    resources = [_user(session, conn, row, user, request) for row, user in chosen]
    return _answer(wire.list_response(resources, total, start))


@router.post("/{connection_id}/Users")
@limiter.limit(_rate_limit)
def create_user(
    request: Request,
    connection_id: int,
    body: bytes | ScimError = Depends(_read_body),  # noqa: B008 - FastAPI dependency marker.
    session: Session = Depends(get_session),  # noqa: B008 - FastAPI dependency marker.
):
    try:
        conn, token = _authenticated(session, connection_id, request)
        raw, observed = _observed(request, body)
        changes = wire.parse_user(wire.parse_body(raw))
        row, user = scim_users.provision(session, conn, token, changes, observed)
    except ScimError as exc:
        return _error(exc)
    return _with_etag(_user(session, conn, row, user, request), 201)


@router.get("/{connection_id}/Users/{scim_id}", name=USER_ROUTE)
@limiter.limit(_rate_limit)
def get_user(
    request: Request,
    connection_id: int,
    scim_id: str,
    session: Session = Depends(get_session),  # noqa: B008 - FastAPI dependency marker.
):
    try:
        conn, _ = _authenticated(session, connection_id, request)
        row, user = scim_directory.by_id(session, conn, scim_id)
    except ScimError as exc:
        return _error(exc)
    return _with_etag(_user(session, conn, row, user, request))


def _change(
    request: Request,
    session: Session,
    connection_id: int,
    scim_id: str,
    body: bytes | ScimError,
    parse,
) -> Response:
    try:
        conn, token = _authenticated(session, connection_id, request)
        row, user = scim_directory.by_id(session, conn, scim_id)
        raw, observed = _observed(request, body)
        changes = parse(wire.parse_body(raw))
        # Locked and re-read only now, after the body: If-Match is checked
        # against the resource as it stands, and the write is conditional.
        expected = scim_users.locked(
            session, conn, row, user, request.headers.get("If-Match")
        )
        scim_users.apply(session, conn, token, row, user, changes, observed, expected)
    except ScimError as exc:
        return _error(exc)
    session.refresh(row)
    return _with_etag(_user(session, conn, row, user, request))


@router.put("/{connection_id}/Users/{scim_id}")
@limiter.limit(_rate_limit)
def replace_user(
    request: Request,
    connection_id: int,
    scim_id: str,
    body: bytes | ScimError = Depends(_read_body),  # noqa: B008 - FastAPI dependency marker.
    session: Session = Depends(get_session),  # noqa: B008 - FastAPI dependency marker.
):
    return _change(request, session, connection_id, scim_id, body, wire.parse_user)


@router.patch("/{connection_id}/Users/{scim_id}")
@limiter.limit(_rate_limit)
def patch_user(
    request: Request,
    connection_id: int,
    scim_id: str,
    body: bytes | ScimError = Depends(_read_body),  # noqa: B008 - FastAPI dependency marker.
    session: Session = Depends(get_session),  # noqa: B008 - FastAPI dependency marker.
):
    return _change(request, session, connection_id, scim_id, body, wire.parse_patch)


@router.delete("/{connection_id}/Users/{scim_id}")
@limiter.limit(_rate_limit)
def delete_user(
    request: Request,
    connection_id: int,
    scim_id: str,
    body: bytes | ScimError = Depends(_read_body),  # noqa: B008 - FastAPI dependency marker.
    session: Session = Depends(get_session),  # noqa: B008 - FastAPI dependency marker.
):
    try:
        conn, token = _authenticated(session, connection_id, request)
        row, user = scim_directory.by_id(session, conn, scim_id)
        _, observed = _observed(request, body)
        expected = scim_users.locked(
            session, conn, row, user, request.headers.get("If-Match")
        )
        scim_users.deactivate(
            session, conn, token, row, user, observed, expected, delete=True
        )
    except ScimError as exc:
        return _error(exc)
    return Response(status_code=204, headers={"Cache-Control": "no-store"})
