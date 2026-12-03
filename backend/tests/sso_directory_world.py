"""A fake Microsoft Graph and Google Directory, and the data of the directory
group sync tests (issue #716; ``docs/design/sso-group-sync.md``). No network.

``FakeDirectory`` answers the four calls of ``directory_client`` through an
``httpx.MockTransport``: the Entra token, ``getMemberGroups``, the Google
token (checking the service account's assertion against the public half of
a key generated when the test runs) and ``groups.list`` with paging. A test
sets ``groups`` (directory id to group ids or addresses) and may queue
answers in ``script`` for the next reads. No secret is a literal: the
client secret, the Fernet key, the RSA key and the access tokens are all
generated at runtime.
"""

from __future__ import annotations

import json
import secrets
import uuid
from urllib.parse import parse_qs

import crypto
import httpx
import jwt
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from models import CompanyMember, SsoDirectorySync, SsoIdentity, User
from services.platform import sso_directory, sso_directory_reader, sso_directory_sync
from sqlmodel import select
from sso_fake_idp import company, connect
from sso_group_world import groups_on, pair, team

ENTRA_GROUP = str(uuid.UUID(int=0x1234_5678_9ABC_4DEF_8123_4567_89AB_CDEF))
OTHER_ENTRA_GROUP = str(uuid.UUID(int=0x2234_5678_9ABC_4DEF_8123_4567_89AB_CDEF))
UNMAPPED_ENTRA_GROUP = str(uuid.UUID(int=0x3234_5678_9ABC_4DEF_8123_4567_89AB_CDEF))
GOOGLE_GROUP = "engineering@acme.test"
UNMAPPED_GOOGLE_GROUP = "payroll@acme.test"
SERVICE_ACCOUNT = "group-sync@acme-project.iam.gserviceaccount.com"


def new_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def pem(key) -> str:
    return key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()


def key_file(key, address: str = SERVICE_ACCOUNT, **extra) -> str:
    """A service account key file as Google issues it, with a runtime key."""
    data = {
        "type": "service_account",
        "client_email": address,
        "private_key": pem(key),
        "private_key_id": secrets.token_hex(20),
        "token_uri": "https://oauth2.googleapis.com/token",
    }
    data.update(extra)
    return json.dumps(data)


class FakeDirectory:
    def __init__(self):
        self.groups: dict[str, list] = {}
        self.script: list[httpx.Response] = []
        self.token_script: list[httpx.Response] = []
        self.requests: list[httpx.Request] = []
        self.token_forms: list[dict] = []
        self.assertions: list[dict] = []
        self.sleeps: list[float] = []
        self.google_key = new_key()
        self.page_size = 200
        self.tokens: set[str] = set()

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)

    def _token(self, request: httpx.Request) -> httpx.Response:
        form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        self.token_forms.append(form)
        if self.token_script:
            return self.token_script.pop(0)
        if request.url.host == "oauth2.googleapis.com":
            claims = jwt.decode(
                form["assertion"],
                self.google_key.public_key(),
                algorithms=["RS256"],
                audience="https://oauth2.googleapis.com/token",
            )
            self.assertions.append(claims)
        token = secrets.token_urlsafe(24)
        self.tokens.add(token)
        return httpx.Response(200, json={"access_token": token, "expires_in": 3600})

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.host in ("login.microsoftonline.com", "oauth2.googleapis.com"):
            return self._token(request)
        auth = request.headers.get("authorization", "")
        if auth.removeprefix("Bearer ") not in self.tokens:
            return httpx.Response(
                401, json={"error": {"code": "InvalidAuthenticationToken"}}
            )
        if self.script:
            return self.script.pop(0)
        if request.url.host == "graph.microsoft.com":
            oid = request.url.path.split("/")[3]
            if oid not in self.groups:
                return httpx.Response(
                    404, json={"error": {"code": "Request_ResourceNotFound"}}
                )
            return httpx.Response(200, json={"value": self.groups[oid]})
        if request.url.host == "admin.googleapis.com":
            key = request.url.params["userKey"]
            if key not in self.groups:
                return httpx.Response(404, json={"error": {"code": 404}})
            start = int(request.url.params.get("pageToken", "0"))
            page = self.groups[key][start : start + self.page_size]
            body = {"groups": [{"email": e} for e in page]}
            if start + self.page_size < len(self.groups[key]):
                body["nextPageToken"] = str(start + self.page_size)
            return httpx.Response(200, json=body)
        return httpx.Response(404)

    def reads(self) -> list[httpx.Request]:
        return [
            r
            for r in self.requests
            if r.url.host in ("graph.microsoft.com", "admin.googleapis.com")
        ]


def install(monkeypatch) -> FakeDirectory:
    """The fake directory as the reader's transport, a Fernet key, no sleeping."""
    fake = FakeDirectory()
    monkeypatch.setattr(
        sso_directory_reader, "HTTP_TRANSPORT", httpx.MockTransport(fake.handler)
    )
    monkeypatch.setattr(sso_directory_reader, "SLEEP", fake.sleep)
    key = Fernet.generate_key().decode()
    monkeypatch.setattr(crypto, "_configured_key", lambda: key)
    from config import settings

    monkeypatch.setattr(settings, "SSO_GROUP_SYNC_REQUESTS_PER_MINUTE", 0)
    monkeypatch.setattr(settings, "SSO_GROUP_SYNC_INTERVAL_MINUTES", 60)
    return fake


def owner(session, company_id: int) -> User:
    user = User(
        email=f"owner-{secrets.token_hex(3)}@acme.test", full_name="O", password_hash=""
    )
    session.add(user)
    session.commit()
    session.add(
        CompanyMember(company_id=company_id, user_id=user.id, human_role="Owner")
    )
    session.commit()
    return user


def person(session, conn, directory_id: str | None, role: str = "Viewer") -> User:
    """A member of *conn*'s company with an identity on it."""
    user = User(
        email=f"p-{secrets.token_hex(4)}@acme.test", full_name="P", password_hash=""
    )
    session.add(user)
    session.commit()
    session.add(
        CompanyMember(company_id=conn.company_id, user_id=user.id, human_role=role)
    )
    session.add(
        SsoIdentity(
            user_id=user.id,
            connection_id=conn.id,
            issuer=conn.issuer,
            subject=f"sub-{secrets.token_hex(4)}",
            directory_id=directory_id,
        )
    )
    session.commit()
    return user


def entra_world(session, group: str = ENTRA_GROUP):
    """A company on Entra with the groups claim, one SSO team mapped from
    *group*, and an enabled directory sync."""
    acme = company(session)
    conn = groups_on(
        session,
        connect(session, acme.id, preset="entra", tenant=str(uuid.uuid4())),
    )
    platform = team(session, acme.id)
    pair(session, conn, group, platform)
    boss = owner(session, acme.id)
    sso_directory.save(
        session,
        conn,
        boss,
        enabled_=True,
        client_id=str(uuid.uuid4()),
        secret=secrets.token_urlsafe(32),
    )
    return acme, conn, platform, boss


def google_world(session, fake: FakeDirectory, subject: str | None = None):
    """A company on Google with an SSO team mapped from ``GOOGLE_GROUP``."""
    acme = company(session)
    conn = groups_on(session, connect(session, acme.id, preset="google"))
    boss = owner(session, acme.id)
    sso_directory.save(
        session,
        conn,
        boss,
        enabled_=True,
        client_id=None,
        secret=key_file(fake.google_key),
        subject=subject,
    )
    platform = team(session, acme.id)
    pair(session, conn, GOOGLE_GROUP, platform)
    return acme, conn, platform, boss


def sync_row(session, conn) -> SsoDirectorySync:
    session.expire_all()
    return session.exec(
        select(SsoDirectorySync).where(SsoDirectorySync.connection_id == conn.id)
    ).one()


def run(session, conn):
    """One run of *conn*'s sync, as the scheduler would start it."""
    session.expire_all()
    return sso_directory_sync.run_connection(session, sync_row(session, conn), conn)


def guid() -> str:
    return str(uuid.uuid4())
