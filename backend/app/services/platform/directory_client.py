"""The directories' HTTP adapter: Microsoft Graph and the Google Admin SDK
Directory API, for the group sync (issue #716; ``docs/design/sso-group-sync.md``).

Four operations, each at a host fixed here and never taken from data or from
an answer (Google pages by ``pageToken``, never by a link):

- ``entra_token``: the OAuth 2.0 client credentials grant (RFC 6749 §4.4) at
  ``login.microsoftonline.com/{tenant}``, the tenant a GUID (never
  ``common``), for ``https://graph.microsoft.com/.default``;
- ``entra_member_groups``: ``POST /v1.0/users/{oid}/getMemberGroups`` with
  ``securityEnabledOnly: false``, the person by their object id (a GUID);
- ``google_token``: the JWT bearer grant (RFC 7523) at
  ``oauth2.googleapis.com``, with an assertion the caller signed;
- ``google_groups``: one page of ``groups.list?userKey=…`` with only the
  groups' addresses asked (``fields``).

It returns data and raises named errors, never a transport exception, and an
error never carries a body, a token or a secret: ``DirectoryThrottled``
(429, or 503 with ``Retry-After``; ``retry_after`` in seconds),
``DirectoryRefused`` (401, 403, or a token endpoint's ``invalid_client``),
``DirectoryNotFound`` (404: the directory does not know the person),
``DirectoryTooMany`` (Graph's ``Directory_ResultSizeLimitExceeded``),
``DirectoryBadAnswer`` (anything else that is not a 2xx JSON object, or an
answer over ``MAX_BYTES``) and ``DirectoryUnreachable`` (the transport).
No redirect is followed. *transport* is an httpx transport, for the tests.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import quote, urlencode

import httpx

ENTRA_LOGIN = "https://login.microsoftonline.com"
GRAPH = "https://graph.microsoft.com/v1.0"
GRAPH_SCOPE = "https://graph.microsoft.com/.default"
GOOGLE_TOKEN = "https://oauth2.googleapis.com/token"
GOOGLE_DIRECTORY = "https://admin.googleapis.com/admin/directory/v1/groups"
GOOGLE_SCOPE = "https://www.googleapis.com/auth/admin.directory.group.readonly"
JWT_BEARER = "urn:ietf:params:oauth:grant-type:jwt-bearer"
GOOGLE_PAGE_SIZE = 200  # groups.list's maximum
MAX_BYTES = 4 * 1024 * 1024
MAX_RETRY_AFTER = 86_400
GUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.IGNORECASE
)
GOOGLE_ID_RE = re.compile(r"^[0-9]{1,64}$")
PAGE_TOKEN_RE = re.compile(r"^[A-Za-z0-9_\-.~=+/]{1,2048}$")
USER_AGENT = "La-Fabrique-Directory-Sync"


class DirectoryError(RuntimeError):
    """A directory call that did not give an answer to use; ``reason`` is a
    short fixed name (for the run's record and ``/metrics``)."""

    reason = "bad_answer"

    def __init__(self, detail: str, status: int | None = None):
        super().__init__(detail)
        self.status = status


class DirectoryUnreachable(DirectoryError):
    reason = "unreachable"


class DirectoryThrottled(DirectoryError):
    reason = "throttled"

    def __init__(self, detail: str, status: int, retry_after: float | None):
        super().__init__(detail, status)
        self.retry_after = retry_after


class DirectoryRefused(DirectoryError):
    """The credential or its permissions were refused: 401, 403, or the token
    endpoint's ``invalid_client`` and the like."""

    def __init__(self, detail: str, status: int, reason: str):
        super().__init__(detail, status)
        self.reason = reason


class DirectoryNotFound(DirectoryError):
    reason = "not_found"


class DirectoryTooMany(DirectoryError):
    reason = "too_many"


class DirectoryBadAnswer(DirectoryError):
    reason = "bad_answer"


def retry_after(value: str | None, now: datetime | None = None) -> float | None:
    """``Retry-After`` (RFC 9110 §10.2.3) in seconds: delay-seconds or an
    HTTP date; ``None`` when absent or unreadable, at most a day."""
    if not value:
        return None
    value = value.strip()
    if value.isdigit():
        return float(min(int(value), MAX_RETRY_AFTER))
    try:
        moment = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    seconds = (moment - (now or datetime.now(UTC))).total_seconds()
    return float(min(max(seconds, 0.0), MAX_RETRY_AFTER))


def _error_code(body: Any) -> str | None:
    """The provider's error code, if the body names one (Graph's
    ``error.code``, OAuth's ``error``); a short token, never free text."""
    code = None
    if isinstance(body, dict):
        error = body.get("error")
        code = error.get("code") if isinstance(error, dict) else error
    if isinstance(code, str) and re.fullmatch(r"[A-Za-z0-9_.\-]{1,64}", code):
        return code
    return None


def _check(status: int, headers: httpx.Headers, content: bytes) -> dict[str, Any]:
    try:
        body = json.loads(content or b"null")
    except ValueError:
        body = None
    code = _error_code(body)
    wait = retry_after(headers.get("retry-after"))
    if status == 429 or (status in (503, 504) and wait is not None):
        raise DirectoryThrottled(f"HTTP {status}", status, wait)
    if status == 400 and code == "Directory_ResultSizeLimitExceeded":
        raise DirectoryTooMany(f"HTTP {status}: {code}", status)
    if status in (400, 401) and code in (
        "invalid_client",
        "unauthorized_client",
        "invalid_grant",
        "invalid_scope",
    ):
        raise DirectoryRefused(f"HTTP {status}: {code}", status, "token_refused")
    if status == 401:
        raise DirectoryRefused(
            f"HTTP {status}: {code or 'unauthorized'}", 401, "unauthorized"
        )
    if status == 403:
        raise DirectoryRefused(
            f"HTTP {status}: {code or 'forbidden'}", 403, "forbidden"
        )
    if status == 404:
        raise DirectoryNotFound(f"HTTP {status}", status)
    if not 200 <= status < 300:
        raise DirectoryBadAnswer(f"HTTP {status}: {code or 'error response'}", status)
    if not isinstance(body, dict):
        raise DirectoryBadAnswer(f"HTTP {status}: not a JSON object", status)
    return body


def _send(
    method: str, url: str, timeout: float, transport: Any, **kwargs: Any
) -> dict[str, Any]:
    headers = {"Accept": "application/json", "User-Agent": USER_AGENT}
    headers.update(kwargs.pop("headers", {}))
    try:
        with (
            httpx.Client(
                timeout=timeout, transport=transport, follow_redirects=False
            ) as client,
            client.stream(method, url, headers=headers, **kwargs) as response,
        ):
            content = b""
            for chunk in response.iter_bytes():
                content += chunk
                if len(content) > MAX_BYTES:
                    raise DirectoryBadAnswer("answer too large", response.status_code)
            status, answer_headers = response.status_code, response.headers
    except httpx.HTTPError as exc:
        raise DirectoryUnreachable(type(exc).__name__) from exc
    return _check(status, answer_headers, content)


def _access_token(body: dict[str, Any]) -> str:
    token = body.get("access_token")
    if not isinstance(token, str) or not 1 <= len(token) <= 16_384:
        raise DirectoryBadAnswer("no access token in the answer")
    return token


def entra_token(
    tenant: str, client_id: str, secret: str, timeout: float, transport: Any = None
) -> str:
    """An app-only Graph token for *client_id* in *tenant* (a GUID)."""
    if not GUID_RE.match(tenant or ""):
        raise DirectoryBadAnswer("the tenant is not a GUID")
    body = _send(
        "POST",
        f"{ENTRA_LOGIN}/{tenant.lower()}/oauth2/v2.0/token",
        timeout,
        transport,
        data={
            "grant_type": "client_credentials",
            "client_id": client_id,
            "client_secret": secret,
            "scope": GRAPH_SCOPE,
        },
    )
    return _access_token(body)


def entra_member_groups(
    token: str, object_id: str, timeout: float, transport: Any = None
) -> list[Any]:
    """Every group id (transitive) of the user *object_id*, as Graph sent it."""
    if not GUID_RE.match(object_id or ""):
        raise DirectoryBadAnswer("the user's object id is not a GUID")
    body = _send(
        "POST",
        f"{GRAPH}/users/{object_id.lower()}/getMemberGroups",
        timeout,
        transport,
        json={"securityEnabledOnly": False},
        headers={"Authorization": f"Bearer {token}"},
    )
    values = body.get("value")
    if not isinstance(values, list):
        raise DirectoryBadAnswer("getMemberGroups: no value list")
    return values


def google_token(assertion: str, timeout: float, transport: Any = None) -> str:
    """A Directory API token for the service account that signed *assertion*."""
    body = _send(
        "POST",
        GOOGLE_TOKEN,
        timeout,
        transport,
        data={"grant_type": JWT_BEARER, "assertion": assertion},
    )
    return _access_token(body)


def google_groups(
    token: str,
    user_key: str,
    timeout: float,
    page_token: str | None = None,
    transport: Any = None,
) -> tuple[list[Any], str | None]:
    """One page of the groups *user_key* (Google's user id) is a direct member
    of: the groups as sent, and the next page's token (``None`` at the end)."""
    if not GOOGLE_ID_RE.match(user_key or ""):
        raise DirectoryBadAnswer("the user's id is not a Google user id")
    params = {
        "userKey": user_key,
        "maxResults": str(GOOGLE_PAGE_SIZE),
        "fields": "groups(email),nextPageToken",
    }
    if page_token is not None:
        params["pageToken"] = page_token
    body = _send(
        "GET",
        f"{GOOGLE_DIRECTORY}?{urlencode(params, quote_via=quote)}",
        timeout,
        transport,
        headers={"Authorization": f"Bearer {token}"},
    )
    groups = body.get("groups", [])
    following = body.get("nextPageToken")
    if not isinstance(groups, list):
        raise DirectoryBadAnswer("groups.list: groups is not a list")
    if following is not None and not (
        isinstance(following, str) and PAGE_TOKEN_RE.match(following)
    ):
        raise DirectoryBadAnswer("groups.list: an unreadable page token")
    return groups, following
