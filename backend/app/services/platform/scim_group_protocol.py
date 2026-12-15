"""SCIM 2.0 Groups on the wire, pure (issue #717; RFC 7643 §4.2, RFC 7644).

Nothing here reads the database. A group is the provider's claim of a name
(``displayName``), its own id (``externalId``) and a member list of the
connection's SCIM User ids. This module parses a Group of POST or PUT and
applies a PatchOp to a group's state, the way the large providers send them,
and renders a Group. What a group does to teams is ``scim_group_sync``'s.

Bounds (threat G-D1 of ``docs/design/scim.md``): the 64 KiB body and 50
operations of ``scim_protocol``, at most ``MAX_GROUP_MEMBERS`` members, and
member values of at most 64 characters. A member of ``type: Group`` (a
nested group) is refused: nesting is not supported.

Interoperability: Microsoft Entra ID writes ``"op": "Add"``/``"Remove"`` with
``path: members`` and a list of ``{"value": …}``; Okta removes one member
with ``path: members[value eq "…"]`` and renames with a ``replace`` whose
value is an object holding ``id`` and ``displayName``. All are accepted
(RFC 7644 §3.5.2). A PUT without ``members`` leaves the members as they are,
as a PUT without ``active`` leaves a User active: only a provider that says
``members: []`` empties a group.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field, replace
from typing import Any

from services.platform.scim_protocol import (
    MAX_OPERATIONS,
    MAX_VALUE_CHARS,
    PATCH_SCHEMA,
    ScimError,
    _attribute,
    _require_schema,
    _text,
)

GROUP_SCHEMA = "urn:ietf:params:scim:schemas:core:2.0:Group"
GROUP_FILTER_ATTRIBUTES = {
    "displayname": "displayName",
    "externalid": "externalId",
    "id": "id",
}
MAX_GROUP_MEMBERS = 5000
MAX_MEMBER_VALUE_CHARS = 64
_MEMBER_PATH_RE = re.compile(
    r'^members\[\s*value\s+eq\s+("(?:[^"\\]|\\.)*")\s*\]$', re.IGNORECASE
)


@dataclass(frozen=True)
class GroupState:
    """A group as the provider has said it: members are SCIM User ids."""

    display_name: str
    external_id: str | None = None
    members: frozenset[str] = frozenset()


@dataclass
class GroupBody:
    """A Group of POST or PUT; ``members`` is ``None`` when not sent."""

    display_name: str
    external_id: str | None = None
    members: frozenset[str] | None = None
    ignored: list[str] = field(default_factory=list)


def _member_values(value: Any) -> frozenset[str]:
    """The SCIM User ids of a ``members`` value: a list of objects (or one)."""
    items = [value] if isinstance(value, dict) else value
    if not isinstance(items, list):
        raise ScimError(400, "members: a list of objects", "invalidValue")
    if len(items) > MAX_GROUP_MEMBERS:
        raise ScimError(
            400, f"members: at most {MAX_GROUP_MEMBERS} in a group", "invalidValue"
        )
    ids: set[str] = set()
    for item in items:
        if not isinstance(item, dict):
            raise ScimError(400, "members: each one an object", "invalidValue")
        kind = item.get("type")
        if isinstance(kind, str) and kind.strip().lower() == "group":
            raise ScimError(
                400, "members: nested groups are not supported", "invalidValue"
            )
        member = item.get("value")
        if (
            not isinstance(member, str)
            or not member.strip()
            or len(member) > MAX_MEMBER_VALUE_CHARS
        ):
            raise ScimError(
                400,
                f"members: each value a User id of 1 to {MAX_MEMBER_VALUE_CHARS}",
                "invalidValue",
            )
        ids.add(member.strip())
    return frozenset(ids)


def _optional_text(value: Any, name: str) -> str | None:
    return None if value is None else _text(value, name)


def parse_group(body: dict[str, Any]) -> GroupBody:
    """A Group of POST or PUT (RFC 7644 §3.3, §3.5.1)."""
    _require_schema(body, GROUP_SCHEMA)
    out = GroupBody(display_name=_text(body.get("displayName"), "displayName"))
    out.external_id = _optional_text(body.get("externalId"), "externalId")
    if "members" in body:
        out.members = _member_values(body["members"] or [])
    known = {"schemas", "id", "displayname", "externalid", "members", "meta"}
    out.ignored = sorted(
        str(key)[:MAX_VALUE_CHARS] for key in body if str(key).lower() not in known
    )
    return out


def replaced(state: GroupState, body: GroupBody) -> GroupState:
    """*state* after a PUT of *body*: members kept when not sent."""
    return GroupState(
        display_name=body.display_name,
        external_id=body.external_id,
        members=state.members if body.members is None else body.members,
    )


def _member_path(path: str) -> str | None:
    """The User id a ``members[value eq "…"]`` path names, else ``None``."""
    match = _MEMBER_PATH_RE.match(path.strip())
    if match is None:
        return None
    try:
        value = json.loads(match.group(1))
    except json.JSONDecodeError as exc:
        raise ScimError(
            400, "the path's value is not a valid string", "invalidPath"
        ) from exc
    return value.strip()


def _apply(
    state: GroupState, op: str, path: str, value: Any, ignored: list[str]
) -> GroupState:
    one = _member_path(path)
    if one is not None:
        if op != "remove":
            raise ScimError(400, "a member filter only with remove", "invalidPath")
        return replace(state, members=state.members - {one})
    name = _attribute(path, GROUP_SCHEMA)
    if name == "members":
        if op == "remove":
            if value is None:
                return replace(state, members=frozenset())
            return replace(state, members=state.members - _member_values(value))
        ids = _member_values(value or [])
        return replace(state, members=ids if op == "replace" else state.members | ids)
    if name == "displayname":
        if op == "remove":
            raise ScimError(400, "displayName cannot be removed", "mutability")
        return replace(state, display_name=_text(value, "displayName"))
    if name == "externalid":
        if op == "remove":
            return replace(state, external_id=None)
        return replace(state, external_id=_text(value, "externalId"))
    if name != "id":
        ignored.append(path[:MAX_VALUE_CHARS])
    return state


def apply_patch(
    state: GroupState, body: dict[str, Any]
) -> tuple[GroupState, list[str]]:
    """*state* after a PatchOp (RFC 7644 §3.5.2), the operations in order,
    and the paths ignored. Nothing is applied when any operation is refused:
    the caller writes only the state returned."""
    _require_schema(body, PATCH_SCHEMA)
    operations = body.get("Operations")
    if not isinstance(operations, list) or not operations:
        raise ScimError(400, "Operations: a non-empty list", "invalidSyntax")
    if len(operations) > MAX_OPERATIONS:
        raise ScimError(400, f"Operations: at most {MAX_OPERATIONS}", "tooMany")
    ignored: list[str] = []
    for operation in operations:
        if not isinstance(operation, dict):
            raise ScimError(400, "each operation is an object", "invalidSyntax")
        op = str(operation.get("op") or "").strip().lower()
        if op not in ("add", "replace", "remove"):
            raise ScimError(400, "op: add, replace or remove", "invalidSyntax")
        path, value = operation.get("path"), operation.get("value")
        if isinstance(path, str) and path.strip():
            state = _apply(state, op, path, value, ignored)
        elif op != "remove" and isinstance(value, dict):
            for key, item in value.items():
                state = _apply(state, op, str(key), item, ignored)
        else:
            raise ScimError(400, "a path, or an object value", "noTarget")
    if len(state.members) > MAX_GROUP_MEMBERS:
        raise ScimError(
            400, f"members: at most {MAX_GROUP_MEMBERS} in a group", "invalidValue"
        )
    return state, ignored


def wants_members(excluded: str | None, attributes: str | None) -> bool:
    """Whether an answer carries ``members`` (RFC 7644 §3.4.2.5): not when
    ``excludedAttributes`` names it, nor when ``attributes`` leaves it out."""

    def names(text: str | None) -> set[str]:
        return {_attribute(part, GROUP_SCHEMA) for part in (text or "").split(",")}

    if excluded and "members" in names(excluded):
        return False
    return not attributes or "members" in names(attributes)


def etag(version: int, state: GroupState) -> str:
    """The group's validator, from its write counter and what it shows."""
    shown = json.dumps([state.display_name, state.external_id, sorted(state.members)])
    digest = hashlib.sha256(shown.encode("utf-8")).hexdigest()[:16]
    return f'W/"{version}-{digest}"'


def render_group(
    *,
    scim_id: str,
    state: GroupState,
    member_display: dict[str, str],
    version: int,
    created: str | None,
    modified: str | None,
    location: str,
    include_members: bool = True,
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "schemas": [GROUP_SCHEMA],
        "id": scim_id,
        "displayName": state.display_name,
        "meta": {
            "resourceType": "Group",
            "created": created,
            "lastModified": modified,
            "location": location,
            "version": etag(version, state),
        },
    }
    if state.external_id is not None:
        out["externalId"] = state.external_id
    if include_members:
        out["members"] = [
            {"value": member, "type": "User", "display": member_display.get(member)}
            for member in sorted(state.members)
        ]
    return out
