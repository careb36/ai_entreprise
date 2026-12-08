"""Helpers for the SCIM tests (issue #717): a company with a connection, its
SCIM token minted at run time (never a literal), and SCIM calls."""

from __future__ import annotations

import json
import secrets

import auth_tokens
from config import settings
from models import AuditLog, CompanyMember
from services.platform import scim_tokens
from sqlmodel import select
from sso_fake_idp import company, connect, member

SCIM = "application/scim+json"
PATCH_SCHEMA = "urn:ietf:params:scim:api:messages:2.0:PatchOp"
USER_SCHEMA = "urn:ietf:params:scim:schemas:core:2.0:User"


def configure(monkeypatch) -> None:
    """Authentication on, a signing key made now, limits out of the way."""
    monkeypatch.setattr(settings, "AUTH_REQUIRED", True)
    monkeypatch.setattr(settings, "SCIM_RATE_LIMIT", "10000/minute")
    monkeypatch.setattr(settings, "SSO_BREAK_GLASS_EMAILS", "")
    key = secrets.token_urlsafe(48)
    monkeypatch.setattr(auth_tokens, "_configured_key", lambda: key)


class World:
    def __init__(self, session, **connection):
        self.session = session
        self.company = company(session)
        self.conn = connect(session, self.company.id, **connection)
        self.owner, self.owner_headers = member(session, self.company.id, "Owner")
        token, raw = scim_tokens.issue(
            session, self.conn, self.owner.email, self.owner.id
        )
        self.token = token
        self.headers = {"Authorization": f"Bearer {raw}", "Content-Type": SCIM}

    @property
    def base(self) -> str:
        return f"/v1/scim/v2/{self.conn.id}"


def body(data: dict) -> bytes:
    return json.dumps(data).encode()


def find(client, world: World, email: str) -> dict:
    """The User a provider finds by ``userName``, as Entra does first."""
    answer = client.get(
        f"{world.base}/Users",
        params={"filter": f'userName eq "{email}"'},
        headers=world.headers,
    )
    assert answer.status_code == 200, answer.text
    (found,) = answer.json()["Resources"]
    return found


def patch_active(client, world: World, scim_id: str, value, **extra) -> object:
    raw = body(
        {
            "schemas": [PATCH_SCHEMA],
            "Operations": [{"op": "Replace", "path": "active", "value": value}],
        }
    )
    return client.patch(
        f"{world.base}/Users/{scim_id}",
        content=raw,
        headers={**world.headers, **extra},
    )


def is_member(session, company_id: int, user_id: int) -> bool:
    return (
        session.exec(
            select(CompanyMember).where(
                CompanyMember.company_id == company_id,
                CompanyMember.user_id == user_id,
            )
        ).first()
        is not None
    )


def audits(session, company_id: int, action: str) -> list[AuditLog]:
    return list(
        session.exec(
            select(AuditLog).where(
                AuditLog.company_id == company_id, AuditLog.action == action
            )
        ).all()
    )


GROUP_SCHEMA = "urn:ietf:params:scim:schemas:core:2.0:Group"


def scim_id_of(client, world: World, email: str) -> str:
    """The SCIM id the provider learns for *email*, as it would by a filter."""
    return find(client, world, email)["id"]


def push_group(client, world: World, name: str, members=(), **extra) -> object:
    """POST a Group naming *members* by their SCIM ids."""
    data = {
        "schemas": [GROUP_SCHEMA],
        "displayName": name,
        "members": [{"value": m} for m in members],
        **extra,
    }
    return client.post(
        f"{world.base}/Groups", content=body(data), headers=world.headers
    )


def patch_group(client, world: World, scim_id: str, *operations, **headers) -> object:
    raw = body({"schemas": [PATCH_SCHEMA], "Operations": list(operations)})
    return client.patch(
        f"{world.base}/Groups/{scim_id}",
        content=raw,
        headers={**world.headers, **headers},
    )
