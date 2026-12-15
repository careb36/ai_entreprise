"""SCIM 2.0 discovery, pure (issue #717; RFC 7643 §6 and §7, RFC 7644 §4).

``/Schemas`` and ``/ResourceTypes`` describe what this endpoint actually
reads and answers, no more: a provider that probes them (some do before
their first push) is told the truth. The User schema lists only the
attributes ``scim_protocol`` reads or renders; ``roles``, ``groups`` and
``entitlements`` are absent because they are ignored, so a provider is never
led to think it can assert a role here. No extension schema is offered.
"""

from __future__ import annotations

from typing import Any

from services.platform.scim_group_protocol import GROUP_SCHEMA
from services.platform.scim_protocol import USER_SCHEMA

SCHEMA_SCHEMA = "urn:ietf:params:scim:schemas:core:2.0:Schema"
RESOURCE_TYPE_SCHEMA = "urn:ietf:params:scim:schemas:core:2.0:ResourceType"


def _attribute(
    name: str,
    description: str,
    *,
    kind: str = "string",
    required: bool = False,
    mutability: str = "readWrite",
    returned: str = "default",
    uniqueness: str = "none",
    case_exact: bool = False,
    multi: bool = False,
    sub: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "name": name,
        "type": kind,
        "multiValued": multi,
        "description": description,
        "required": required,
        "caseExact": case_exact,
        "mutability": mutability,
        "returned": returned,
        "uniqueness": uniqueness,
    }
    if sub is not None:
        out["subAttributes"] = sub
    return out


def _user_attributes() -> list[dict[str, Any]]:
    return [
        _attribute(
            "userName",
            "The person's email address; it cannot change through SCIM.",
            required=True,
            mutability="immutable",
            uniqueness="server",
        ),
        _attribute(
            "externalId", "The provider's own id of the person.", case_exact=True
        ),
        _attribute("displayName", "The person's name, read on creation."),
        _attribute(
            "name",
            "The person's name, read on creation.",
            kind="complex",
            sub=[
                _attribute("formatted", "The full name."),
                _attribute("givenName", "The given name."),
                _attribute("familyName", "The family name."),
            ],
        ),
        _attribute(
            "emails",
            "The person's address, the same as userName.",
            kind="complex",
            multi=True,
            mutability="readOnly",
            sub=[
                _attribute("value", "The address.", mutability="readOnly"),
                _attribute("type", "Always work.", mutability="readOnly"),
                _attribute(
                    "primary", "Always true.", kind="boolean", mutability="readOnly"
                ),
            ],
        ),
        _attribute(
            "active",
            "Whether the person is a member of the company; false removes them.",
            kind="boolean",
        ),
    ]


def _group_attributes() -> list[dict[str, Any]]:
    return [
        _attribute(
            "displayName",
            "The group's name, unique in this connection.",
            required=True,
            uniqueness="server",
        ),
        _attribute(
            "externalId", "The provider's own id of the group.", case_exact=True
        ),
        _attribute(
            "members",
            "Users of this connection in the group; nested groups are refused.",
            kind="complex",
            multi=True,
            sub=[
                _attribute(
                    "value",
                    "The User's id.",
                    case_exact=True,
                    mutability="immutable",
                ),
                _attribute("type", "Always User.", mutability="immutable"),
                _attribute("display", "The User's address.", mutability="readOnly"),
            ],
        ),
    ]


def schemas(base: str) -> list[dict[str, Any]]:
    """The User and Group schemas (RFC 7643 §7), located under *base*."""
    return [
        {
            "schemas": [SCHEMA_SCHEMA],
            "id": schema_id,
            "name": name,
            "description": description,
            "attributes": attributes,
            "meta": {
                "resourceType": "Schema",
                "location": f"{base}/Schemas/{schema_id}",
            },
        }
        for schema_id, name, description, attributes in (
            (USER_SCHEMA, "User", "A member of the company", _user_attributes()),
            (GROUP_SCHEMA, "Group", "A group of Users", _group_attributes()),
        )
    ]


def resource_types(base: str) -> list[dict[str, Any]]:
    """The User and Group resource types (RFC 7643 §6)."""
    return [
        {
            "schemas": [RESOURCE_TYPE_SCHEMA],
            "id": name,
            "name": name,
            "endpoint": endpoint,
            "description": description,
            "schema": schema,
            "schemaExtensions": [],
            "meta": {
                "resourceType": "ResourceType",
                "location": f"{base}/ResourceTypes/{name}",
            },
        }
        for name, endpoint, description, schema in (
            ("User", "/Users", "A member of the company", USER_SCHEMA),
            ("Group", "/Groups", "A group of Users", GROUP_SCHEMA),
        )
    ]


def find(resources: list[dict[str, Any]], resource_id: str) -> dict[str, Any] | None:
    """The resource with *resource_id* (schema URNs compared without case)."""
    wanted = resource_id.strip().lower()
    return next((r for r in resources if r["id"].lower() == wanted), None)
