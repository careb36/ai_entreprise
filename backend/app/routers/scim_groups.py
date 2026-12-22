"""
SCIM 2.0 router — Groups and discovery (issue #717, second slice).

Base URL, one per SSO connection: ``/v1/scim/v2/{connection_id}``.

- ``GET    …/Schemas`` and ``…/Schemas/{id}``             — RFC 7643 §7.
- ``GET    …/ResourceTypes`` and ``…/ResourceTypes/{id}`` — RFC 7643 §6.
- ``GET    …/Groups``      — ``filter=displayName eq "…"`` (or ``externalId``,
  ``id``), ``startIndex``, ``count``; ``excludedAttributes=members``. A list
  without a filter leaves ``members`` out, so an answer stays bounded.
- ``POST   …/Groups``      — create a group with its members.
- ``GET    …/Groups/{id}`` — one group, with its members.
- ``PUT    …/Groups/{id}`` — replace; ``members`` absent keeps them.
- ``PATCH  …/Groups/{id}`` — add, remove or replace members, rename.
- ``DELETE …/Groups/{id}`` — forget the group; no team changes.

Authentication, rate limit, body bounds, error shape and the request as
observed are ``routers/scim.py``'s, shared. What a group does to teams is
the group mapping's (``services/platform/scim_group_sync.py``). Design and
threat model: ``docs/design/scim.md`` (Groups, G-E1 to G-I1).
"""

from database import get_session
from fastapi import APIRouter, Depends, Request, Response
from models import ScimGroup
from security import limiter
from services.platform import scim_group_protocol as gwire
from services.platform import scim_groups, scim_schemas
from services.platform import scim_protocol as wire
from services.platform.scim_protocol import ScimError
from sqlmodel import Session

from routers.scim import (
    _answer,
    _authenticated,
    _error,
    _observed,
    _rate_limit,
    _read_body,
    _with_etag,
)

router = APIRouter(prefix="/v1/scim/v2", tags=["SCIM"])
GROUP_ROUTE = "scim_get_group"


def _base(request: Request, connection_id: int) -> str:
    return str(request.base_url).rstrip("/") + f"/v1/scim/v2/{connection_id}"


def _group(
    session: Session,
    group: ScimGroup,
    request: Request,
    include_members: bool = True,
) -> dict:
    members = scim_groups.members_of(session, group)
    location = str(
        request.url_for(
            GROUP_ROUTE, connection_id=group.connection_id, scim_id=group.scim_id
        )
    )
    return gwire.render_group(
        scim_id=group.scim_id,
        state=gwire.GroupState(
            group.display_name, group.external_id, frozenset(members)
        ),
        member_display={scim_id: email for scim_id, (_, email) in members.items()},
        version=group.version,
        created=group.created_at.isoformat() if group.created_at else None,
        modified=group.updated_at.isoformat() if group.updated_at else None,
        location=location,
        include_members=include_members,
    )


def _discovery(request: Request, session: Session, connection_id: int, build, one):
    try:
        _authenticated(session, connection_id, request)
    except ScimError as exc:
        return _error(exc)
    resources = build(_base(request, connection_id))
    if one is None:
        return _answer(wire.list_response(resources, len(resources), 1))
    found = scim_schemas.find(resources, one)
    if found is None:
        return _error(ScimError(404, "no such resource"))
    return _answer(found)


@router.get("/{connection_id}/Schemas")
@limiter.limit(_rate_limit)
def list_schemas(
    request: Request,
    connection_id: int,
    session: Session = Depends(get_session),  # noqa: B008 - FastAPI dependency marker.
):
    return _discovery(request, session, connection_id, scim_schemas.schemas, None)


@router.get("/{connection_id}/Schemas/{schema_id}")
@limiter.limit(_rate_limit)
def get_schema(
    request: Request,
    connection_id: int,
    schema_id: str,
    session: Session = Depends(get_session),  # noqa: B008 - FastAPI dependency marker.
):
    return _discovery(request, session, connection_id, scim_schemas.schemas, schema_id)


@router.get("/{connection_id}/ResourceTypes")
@limiter.limit(_rate_limit)
def list_resource_types(
    request: Request,
    connection_id: int,
    session: Session = Depends(get_session),  # noqa: B008 - FastAPI dependency marker.
):
    return _discovery(
        request, session, connection_id, scim_schemas.resource_types, None
    )


@router.get("/{connection_id}/ResourceTypes/{type_id}")
@limiter.limit(_rate_limit)
def get_resource_type(
    request: Request,
    connection_id: int,
    type_id: str,
    session: Session = Depends(get_session),  # noqa: B008 - FastAPI dependency marker.
):
    return _discovery(
        request, session, connection_id, scim_schemas.resource_types, type_id
    )


@router.get("/{connection_id}/Groups")
@limiter.limit(_rate_limit)
def list_groups(
    request: Request,
    connection_id: int,
    filter: str | None = None,
    startIndex: int | None = None,
    count: int | None = None,
    excludedAttributes: str | None = None,
    attributes: str | None = None,
    session: Session = Depends(get_session),  # noqa: B008 - FastAPI dependency marker.
):
    try:
        conn, _ = _authenticated(session, connection_id, request)
        wanted = wire.parse_filter(
            filter, gwire.GROUP_FILTER_ATTRIBUTES, gwire.GROUP_SCHEMA
        )
    except ScimError as exc:
        return _error(exc)
    start, size = wire.page(startIndex, count)
    total, rows = scim_groups.page(session, conn, wanted, start, size)
    members = wanted is not None and gwire.wants_members(excludedAttributes, attributes)
    resources = [_group(session, row, request, members) for row in rows]
    return _answer(wire.list_response(resources, total, start))


@router.post("/{connection_id}/Groups")
@limiter.limit(_rate_limit)
def create_group(
    request: Request,
    connection_id: int,
    body: bytes | ScimError = Depends(_read_body),  # noqa: B008 - FastAPI dependency marker.
    session: Session = Depends(get_session),  # noqa: B008 - FastAPI dependency marker.
):
    try:
        conn, token = _authenticated(session, connection_id, request)
        raw, observed = _observed(request, body)
        parsed = gwire.parse_group(wire.parse_body(raw))
        group = scim_groups.create(session, conn, token, parsed, observed)
    except ScimError as exc:
        return _error(exc)
    return _with_etag(_group(session, group, request), 201)


@router.get("/{connection_id}/Groups/{scim_id}", name=GROUP_ROUTE)
@limiter.limit(_rate_limit)
def get_group(
    request: Request,
    connection_id: int,
    scim_id: str,
    excludedAttributes: str | None = None,
    attributes: str | None = None,
    session: Session = Depends(get_session),  # noqa: B008 - FastAPI dependency marker.
):
    try:
        conn, _ = _authenticated(session, connection_id, request)
        group = scim_groups.by_id(session, conn, scim_id)
    except ScimError as exc:
        return _error(exc)
    members = gwire.wants_members(excludedAttributes, attributes)
    return _with_etag(_group(session, group, request, members))


def _change(
    request: Request,
    session: Session,
    connection_id: int,
    scim_id: str,
    body: bytes | ScimError,
    put: bool,
) -> Response:
    try:
        conn, token = _authenticated(session, connection_id, request)
        group = scim_groups.by_id(session, conn, scim_id)
        raw, observed = _observed(request, body)
        content = wire.parse_body(raw)
        parsed = gwire.parse_group(content) if put else None
        expected, before = scim_groups.locked(
            session, group, request.headers.get("If-Match")
        )
        if parsed is not None:
            after, ignored = gwire.replaced(before, parsed), parsed.ignored
        else:
            after, ignored = gwire.apply_patch(before, content)
        scim_groups.write(
            session, conn, token, group, before, after, observed, expected, ignored
        )
    except ScimError as exc:
        return _error(exc)
    session.refresh(group)
    return _with_etag(_group(session, group, request))


@router.put("/{connection_id}/Groups/{scim_id}")
@limiter.limit(_rate_limit)
def replace_group(
    request: Request,
    connection_id: int,
    scim_id: str,
    body: bytes | ScimError = Depends(_read_body),  # noqa: B008 - FastAPI dependency marker.
    session: Session = Depends(get_session),  # noqa: B008 - FastAPI dependency marker.
):
    return _change(request, session, connection_id, scim_id, body, put=True)


@router.patch("/{connection_id}/Groups/{scim_id}")
@limiter.limit(_rate_limit)
def patch_group(
    request: Request,
    connection_id: int,
    scim_id: str,
    body: bytes | ScimError = Depends(_read_body),  # noqa: B008 - FastAPI dependency marker.
    session: Session = Depends(get_session),  # noqa: B008 - FastAPI dependency marker.
):
    return _change(request, session, connection_id, scim_id, body, put=False)


@router.delete("/{connection_id}/Groups/{scim_id}")
@limiter.limit(_rate_limit)
def delete_group(
    request: Request,
    connection_id: int,
    scim_id: str,
    body: bytes | ScimError = Depends(_read_body),  # noqa: B008 - FastAPI dependency marker.
    session: Session = Depends(get_session),  # noqa: B008 - FastAPI dependency marker.
):
    try:
        conn, token = _authenticated(session, connection_id, request)
        group = scim_groups.by_id(session, conn, scim_id)
        _, observed = _observed(request, body)
        scim_groups.locked(session, group, request.headers.get("If-Match"))
        scim_groups.remove(session, conn, token, group, observed)
    except ScimError as exc:
        return _error(exc)
    return Response(status_code=204, headers={"Cache-Control": "no-store"})
