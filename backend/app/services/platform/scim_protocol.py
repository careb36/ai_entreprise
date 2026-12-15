"""SCIM 2.0 wire format, pure (issue #717; RFC 7643 and RFC 7644).

Nothing here reads the database. It parses what an identity provider sends
(a filter, a PATCH, a User for POST or PUT) into the few values La Fabrique
acts on, and renders a User, a list and an error the way the RFCs spell
them. The body is the provider's claim: it is bounded in size and depth,
and only ``userName``, ``externalId``, ``active`` and a display name are
read. ``roles``, ``groups``, ``entitlements`` and the enterprise extension
are ignored, so a provider can never assert a role here (and never Owner).

Interoperability, after what the large providers send: Microsoft Entra ID
writes ``"op": "Replace"`` and booleans as the strings ``"True"`` and
``"False"``; Okta sends ``active`` through PUT and PATCH without a path.
Both are accepted (RFC 7644 §3.5.2 allows the operation without a path).
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Any

USER_SCHEMA = "urn:ietf:params:scim:schemas:core:2.0:User"
LIST_SCHEMA = "urn:ietf:params:scim:api:messages:2.0:ListResponse"
PATCH_SCHEMA = "urn:ietf:params:scim:api:messages:2.0:PatchOp"
ERROR_SCHEMA = "urn:ietf:params:scim:api:messages:2.0:Error"
SPC_SCHEMA = "urn:ietf:params:scim:schemas:core:2.0:ServiceProviderConfig"
MEDIA_TYPE = "application/scim+json"
MAX_BODY_BYTES = 64 * 1024
MAX_OPERATIONS = 50
MAX_PAGE = 100
MAX_VALUE_CHARS = 256
FILTER_ATTRIBUTES = {"username": "userName", "externalid": "externalId", "id": "id"}
_FILTER_RE = re.compile(
    r'^\s*([A-Za-z0-9.:]+)\s+eq\s+("(?:[^"\\]|\\.)*")\s*$', re.IGNORECASE
)
_EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[a-z0-9.-]{1,253}$")


class ScimError(Exception):
    """An answer in RFC 7644 §3.12's error shape."""

    def __init__(self, status: int, detail: str, scim_type: str | None = None):
        super().__init__(detail)
        self.status = status
        self.detail = detail
        self.scim_type = scim_type

    def body(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "schemas": [ERROR_SCHEMA],
            "status": str(self.status),
            "detail": self.detail,
        }
        if self.scim_type:
            out["scimType"] = self.scim_type
        return out


def parse_body(raw: bytes) -> dict[str, Any]:
    if len(raw) > MAX_BODY_BYTES:
        raise ScimError(413, f"the body exceeds {MAX_BODY_BYTES} bytes")
    try:
        body = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ScimError(400, "the body is not JSON", "invalidSyntax") from exc
    if not isinstance(body, dict):
        raise ScimError(400, "the body is not a JSON object", "invalidSyntax")
    return body


def _require_schema(body: dict[str, Any], schema: str) -> None:
    """``schemas`` must be an array of strings naming *schema* (RFC 7643 §3);
    a bare string, a number or a mixed list is a 400, never a 500."""
    schemas = body.get("schemas")
    if not isinstance(schemas, list) or not all(isinstance(s, str) for s in schemas):
        raise ScimError(400, "schemas: an array of strings", "invalidSyntax")
    if schema not in schemas:
        raise ScimError(400, f"schemas: must name {schema}", "invalidSyntax")


def _attribute(name: str, schema: str = USER_SCHEMA) -> str:
    """*name* without *schema*'s URN prefix, lowercased (attribute names
    are case-insensitive, RFC 7643 §2.1)."""
    lowered = name.strip().lower()
    prefix = schema.lower() + ":"
    return lowered.removeprefix(prefix)


def parse_filter(
    text: str | None,
    attributes: dict[str, str] = FILTER_ATTRIBUTES,
    schema: str = USER_SCHEMA,
) -> tuple[str, str] | None:
    """``(attribute, value)`` of ``<attribute> eq "<value>"``; ``None`` for
    no filter. Only *attributes* (for Users ``userName``, ``externalId`` and
    ``id``) with ``eq``: what providers send to match a resource (RFC 7644
    §3.4.2.2)."""
    if text is None or not text.strip():
        return None
    match = _FILTER_RE.match(text) if len(text) <= 2 * MAX_VALUE_CHARS else None
    attribute = attributes.get(_attribute(match.group(1), schema)) if match else None
    if match is None or attribute is None:
        names = ", ".join(sorted(attributes.values()))
        raise ScimError(400, f'only {names} with "eq" is supported', "invalidFilter")
    try:
        value = json.loads(match.group(2))
    except json.JSONDecodeError as exc:  # an escape JSON does not know: "a\q"
        raise ScimError(
            400, "the filter's value is not a valid string", "invalidFilter"
        ) from exc
    return attribute, value


def _text(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_VALUE_CHARS:
        raise ScimError(
            400, f"{name}: a string of 1 to {MAX_VALUE_CHARS}", "invalidValue"
        )
    return value.strip()


def _bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.strip().lower() in ("true", "false"):
        return value.strip().lower() == "true"
    raise ScimError(400, "active: true or false", "invalidValue")


def email_of(value: Any) -> str:
    """The lowercased address a ``userName`` names; refused unless it is one."""
    email = _text(value, "userName").lower()
    if not _EMAIL_RE.match(email):
        raise ScimError(400, "userName: an email address", "invalidValue")
    return email


@dataclass
class Changes:
    """What a request asks of a User; ``None`` means not asked."""

    active: bool | None = None
    user_name: str | None = None
    external_id: str | None = None
    clear_external_id: bool = False
    display_name: str | None = None
    ignored: list[str] = field(default_factory=list)


def _display_name(body: dict[str, Any]) -> str | None:
    name = body.get("name")
    for value in (
        body.get("displayName"),
        name.get("formatted") if isinstance(name, dict) else None,
        " ".join(str(name.get(k)) for k in ("givenName", "familyName") if name.get(k))
        if isinstance(name, dict)
        else None,
    ):
        if isinstance(value, str) and value.strip():
            return value.strip()[:MAX_VALUE_CHARS]
    return None


def parse_user(body: dict[str, Any]) -> Changes:
    """A User of POST or PUT (RFC 7644 §3.3, §3.5.1). ``active`` absent in a
    PUT changes nothing: only a provider that says ``false`` deactivates."""
    _require_schema(body, USER_SCHEMA)
    changes = Changes(user_name=email_of(body.get("userName")))
    if "active" in body:
        changes.active = _bool(body["active"])
    if body.get("externalId") is not None:
        changes.external_id = _text(body["externalId"], "externalId")
    changes.display_name = _display_name(body)
    return changes


def _apply(changes: Changes, op: str, path: str, value: Any) -> None:
    if path == "active":
        if op == "remove":
            raise ScimError(400, "active cannot be removed", "mutability")
        changes.active = _bool(value)
    elif path == "externalid":
        # Operations apply in order (RFC 7644 §3.5.2): the last one wins.
        if op == "remove":
            changes.clear_external_id, changes.external_id = True, None
        else:
            changes.clear_external_id = False
            changes.external_id = _text(value, "externalId")
    elif path == "username":
        if op == "remove":
            raise ScimError(400, "userName cannot be removed", "mutability")
        changes.user_name = email_of(value)
    else:
        changes.ignored.append(path[:MAX_VALUE_CHARS])


def parse_patch(body: dict[str, Any]) -> Changes:
    """A PatchOp (RFC 7644 §3.5.2): ``add``, ``replace`` or ``remove``, with
    a path or with an object of attributes and no path."""
    _require_schema(body, PATCH_SCHEMA)
    operations = body.get("Operations")
    if not isinstance(operations, list) or not operations:
        raise ScimError(400, "Operations: a non-empty list", "invalidSyntax")
    if len(operations) > MAX_OPERATIONS:
        raise ScimError(400, f"Operations: at most {MAX_OPERATIONS}", "tooMany")
    changes = Changes()
    for operation in operations:
        if not isinstance(operation, dict):
            raise ScimError(400, "each operation is an object", "invalidSyntax")
        op = str(operation.get("op") or "").strip().lower()
        if op not in ("add", "replace", "remove"):
            raise ScimError(400, "op: add, replace or remove", "invalidSyntax")
        path, value = operation.get("path"), operation.get("value")
        if isinstance(path, str) and path.strip():
            _apply(changes, op, _attribute(path), value)
        elif op != "remove" and isinstance(value, dict):
            for key, item in value.items():
                _apply(changes, op, _attribute(str(key)), item)
        else:
            raise ScimError(400, "a path, or an object value", "noTarget")
    return changes


def etag(
    version: int,
    email: str,
    full_name: str | None,
    external_id: str | None,
    active: bool,
) -> str:
    """The resource's validator, derived from what it shows as well as from
    SCIM's write counter: a change made outside SCIM (an Owner removing the
    member, a new display name) changes it too (RFC 7644 §3.14)."""
    shown = json.dumps([email, full_name, external_id, active])
    digest = hashlib.sha256(shown.encode("utf-8")).hexdigest()[:16]
    return f'W/"{version}-{digest}"'


def if_match_holds(header: str | None, current: str) -> bool:
    """RFC 7644 §3.14 and RFC 9110 §13.1.1: no header, ``*``, or a list
    that names the *current* validator."""
    if header is None or header.strip() == "*":
        return True
    return any(part.strip() == current for part in header.split(","))


def render_user(
    *,
    scim_id: str,
    email: str,
    full_name: str | None,
    external_id: str | None,
    active: bool,
    version: int,
    created: str | None,
    modified: str | None,
    location: str,
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "schemas": [USER_SCHEMA],
        "id": scim_id,
        "userName": email,
        "displayName": full_name or email,
        "name": {"formatted": full_name or email},
        "emails": [{"value": email, "type": "work", "primary": True}],
        "active": active,
        "meta": {
            "resourceType": "User",
            "created": created,
            "lastModified": modified,
            "location": location,
            "version": etag(version, email, full_name, external_id, active),
        },
    }
    if external_id is not None:
        out["externalId"] = external_id
    return out


def page(start_index: int | None, count: int | None) -> tuple[int, int]:
    """1-based ``startIndex`` and ``count`` clamped (RFC 7644 §3.4.2.4)."""
    start = max(1, start_index or 1)
    size = MAX_PAGE if count is None else min(max(0, count), MAX_PAGE)
    return start, size


def list_response(
    resources: list[dict[str, Any]], total: int, start: int
) -> dict[str, Any]:
    return {
        "schemas": [LIST_SCHEMA],
        "totalResults": total,
        "startIndex": start,
        "itemsPerPage": len(resources),
        "Resources": resources,
    }


def service_provider_config() -> dict[str, Any]:
    """What this endpoint supports (RFC 7643 §5)."""
    return {
        "schemas": [SPC_SCHEMA],
        "patch": {"supported": True},
        "bulk": {"supported": False, "maxOperations": 0, "maxPayloadSize": 0},
        "filter": {"supported": True, "maxResults": MAX_PAGE},
        "changePassword": {"supported": False},
        "sort": {"supported": False},
        "etag": {"supported": True},
        "authenticationSchemes": [
            {
                "type": "oauthbearertoken",
                "name": "Bearer token",
                "description": "The connection's SCIM token, issued by an Owner",
                "primary": True,
            }
        ],
        "meta": {"resourceType": "ServiceProviderConfig"},
    }
