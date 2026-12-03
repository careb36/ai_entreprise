"""The directories' HTTP adapter, ``services/platform/directory_client.py``
(issue #716; ``docs/design/sso-group-sync.md``, Y1, Y2, Y4, Y8, Y9, Y12):
every request goes to a host fixed in code, the tenant and the person's id
are checked before they reach a URL, the forms carry only the grant and the
fixed scope, no redirect is followed, an answer over the cap is refused,
throttling carries the wait asked, and every failure is a named error that
holds no body or secret. Platform context. No network: ``httpx.MockTransport``.
"""

from __future__ import annotations

import secrets
import uuid
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from urllib.parse import parse_qs

import httpx
import pytest
from services.platform import directory_client as client

TENANT = str(uuid.uuid4())
OID = str(uuid.uuid4())


def _transport(answer, seen: list):
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return answer(request) if callable(answer) else answer

    return httpx.MockTransport(handler)


def test_the_entra_token_is_asked_at_the_tenant_with_the_fixed_scope_only():
    seen, value, secret = [], secrets.token_urlsafe(16), secrets.token_urlsafe(24)
    token = client.entra_token(
        TENANT.upper(),
        "app-client",
        secret,
        5.0,
        _transport(httpx.Response(200, json={"access_token": value}), seen),
    )
    assert token == value
    (request,) = seen
    assert str(request.url) == (
        f"https://login.microsoftonline.com/{TENANT}/oauth2/v2.0/token"
    )
    form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
    assert form == {
        "grant_type": "client_credentials",
        "client_id": "app-client",
        "client_secret": secret,
        "scope": "https://graph.microsoft.com/.default",
    }


@pytest.mark.parametrize("tenant", ["common", "organizations", "", "x/../y"])
def test_a_tenant_that_is_not_a_guid_is_never_sent(tenant):
    seen = []
    with pytest.raises(client.DirectoryBadAnswer):
        client.entra_token(tenant, "c", "s", 5.0, _transport(httpx.Response(200), seen))
    assert seen == []


def test_member_groups_by_object_id_and_the_whole_list_is_returned():
    seen, groups = [], [str(uuid.uuid4()) for _ in range(3)]
    values = client.entra_member_groups(
        "token-x",
        OID,
        5.0,
        _transport(httpx.Response(200, json={"value": groups}), seen),
    )
    assert values == groups
    (request,) = seen
    assert request.method == "POST"
    assert (
        str(request.url)
        == f"https://graph.microsoft.com/v1.0/users/{OID}/getMemberGroups"
    )
    assert request.headers["authorization"] == "Bearer token-x"
    assert request.content == b'{"securityEnabledOnly":false}'


@pytest.mark.parametrize("oid", ["ana@acme.test", "../me", "", "not-a-guid"])
def test_a_person_id_that_is_not_a_guid_is_never_sent(oid):
    seen = []
    with pytest.raises(client.DirectoryBadAnswer):
        client.entra_member_groups("t", oid, 5.0, _transport(httpx.Response(200), seen))
    assert seen == []


def test_graph_refusing_too_many_groups_is_named():
    answer = httpx.Response(
        400, json={"error": {"code": "Directory_ResultSizeLimitExceeded"}}
    )
    with pytest.raises(client.DirectoryTooMany):
        client.entra_member_groups("t", OID, 5.0, _transport(answer, []))


@pytest.mark.parametrize(
    ("answer", "error", "reason"),
    [
        (
            httpx.Response(401, json={"error": "invalid_client"}),
            client.DirectoryRefused,
            "token_refused",
        ),
        (httpx.Response(401, json={}), client.DirectoryRefused, "unauthorized"),
        (
            httpx.Response(
                403, json={"error": {"code": "Authorization_RequestDenied"}}
            ),
            client.DirectoryRefused,
            "forbidden",
        ),
        (httpx.Response(404, json={}), client.DirectoryNotFound, "not_found"),
        (httpx.Response(500, text="boom"), client.DirectoryBadAnswer, "bad_answer"),
        (httpx.Response(200, text="[1, 2]"), client.DirectoryBadAnswer, "bad_answer"),
        (
            httpx.Response(200, json={"value": "nope"}),
            client.DirectoryBadAnswer,
            "bad_answer",
        ),
    ],
)
def test_each_failure_is_a_named_error(answer, error, reason):
    with pytest.raises(error) as caught:
        client.entra_member_groups("t", OID, 5.0, _transport(answer, []))
    assert caught.value.reason == reason


def test_throttling_carries_the_wait_asked_in_seconds_or_as_a_date():
    answer = httpx.Response(429, headers={"Retry-After": "17"}, json={})
    with pytest.raises(client.DirectoryThrottled) as caught:
        client.entra_member_groups("t", OID, 5.0, _transport(answer, []))
    assert caught.value.retry_after == 17.0 and caught.value.reason == "throttled"
    later = datetime.now(UTC) + timedelta(seconds=90)
    busy = httpx.Response(
        503, headers={"Retry-After": format_datetime(later, usegmt=True)}
    )
    with pytest.raises(client.DirectoryThrottled) as caught:
        client.google_groups("t", "1234", 5.0, transport=_transport(busy, []))
    assert 80 <= caught.value.retry_after <= 91
    # A 503 without a wait asked is not throttling.
    with pytest.raises(client.DirectoryBadAnswer):
        client.google_groups(
            "t", "1234", 5.0, transport=_transport(httpx.Response(503), [])
        )


def test_retry_after_is_bounded_and_unreadable_values_are_ignored():
    assert client.retry_after("999999999") == client.MAX_RETRY_AFTER
    assert client.retry_after("soon") is None and client.retry_after(None) is None


def test_no_redirect_is_followed():
    seen = []
    answer = httpx.Response(302, headers={"Location": "https://attacker.test/x"})
    with pytest.raises(client.DirectoryBadAnswer):
        client.entra_member_groups("t", OID, 5.0, _transport(answer, seen))
    assert [r.url.host for r in seen] == ["graph.microsoft.com"]


def test_an_answer_over_the_cap_is_refused(monkeypatch):
    monkeypatch.setattr(client, "MAX_BYTES", 64)
    answer = httpx.Response(200, json={"value": ["x" * 100]})
    with pytest.raises(client.DirectoryBadAnswer, match="too large"):
        client.entra_member_groups("t", OID, 5.0, _transport(answer, []))


def test_a_transport_failure_is_unreachable_and_names_only_the_exception():
    def broken(request):
        raise httpx.ConnectError("secret-looking detail", request=request)

    with pytest.raises(client.DirectoryUnreachable) as caught:
        client.google_token("assertion", 5.0, httpx.MockTransport(broken))
    assert str(caught.value) == "ConnectError"


def test_the_google_token_posts_the_assertion_to_the_fixed_endpoint():
    seen, value = [], secrets.token_urlsafe(16)
    token = client.google_token(
        "signed.jwt.value",
        5.0,
        _transport(httpx.Response(200, json={"access_token": value}), seen),
    )
    assert token == value
    (request,) = seen
    assert str(request.url) == "https://oauth2.googleapis.com/token"
    form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
    assert form == {
        "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
        "assertion": "signed.jwt.value",
    }


def test_groups_list_asks_only_addresses_and_pages_by_token_never_by_link():
    seen = []
    first = httpx.Response(
        200,
        json={
            "groups": [{"email": "a@acme.test"}],
            "nextPageToken": "page-2",
            "nextLink": "https://attacker.test/steal",
        },
    )
    groups, following = client.google_groups(
        "t", "1234", 5.0, transport=_transport(first, seen)
    )
    assert groups == [{"email": "a@acme.test"}] and following == "page-2"
    params = seen[0].url.params
    assert seen[0].url.host == "admin.googleapis.com"
    assert seen[0].url.path == "/admin/directory/v1/groups"
    assert params["userKey"] == "1234" and params["maxResults"] == "200"
    assert params["fields"] == "groups(email),nextPageToken"
    client.google_groups(
        "t", "1234", 5.0, page_token=following, transport=_transport(first, seen)
    )
    assert seen[1].url.params["pageToken"] == "page-2"
    assert {r.url.host for r in seen} == {"admin.googleapis.com"}


@pytest.mark.parametrize("key", ["ana@acme.test", "12a", "", "1" * 65])
def test_a_google_user_key_that_is_not_an_id_is_never_sent(key):
    seen = []
    with pytest.raises(client.DirectoryBadAnswer):
        client.google_groups(
            "t", key, 5.0, transport=_transport(httpx.Response(200), seen)
        )
    assert seen == []


def test_an_unreadable_page_token_is_refused():
    answer = httpx.Response(200, json={"groups": [], "nextPageToken": "a b\n"})
    with pytest.raises(client.DirectoryBadAnswer):
        client.google_groups("t", "1234", 5.0, transport=_transport(answer, []))


def test_an_error_never_carries_the_body():
    answer = httpx.Response(500, text="internal detail with a secret inside")
    with pytest.raises(client.DirectoryBadAnswer) as caught:
        client.entra_member_groups("t", OID, 5.0, _transport(answer, []))
    assert "secret" not in str(caught.value)
