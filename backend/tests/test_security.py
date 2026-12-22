"""
Tests for security features: rate limiting, CORS, and security headers.

The request budget (``rate_limit.py``, issue #954) is exercised on the real
application, streams included, and always up to a real 429.
"""

import asyncio
import hashlib
import hmac
import json
import secrets

import auth_tokens
import pytest
import rate_limit
from config import settings
from limits.errors import StorageError
from models import Company, User
from services.platform import api_tokens
from services.platform.in_process_principal import SCOPE_KEY, InProcessPrincipal


def test_security_headers_present(test_client):
    """Verify security headers are added to responses."""
    response = test_client.get("/health")

    assert response.headers.get("X-Content-Type-Options") == "nosniff"
    assert response.headers.get("X-Frame-Options") == "DENY"
    # The legacy XSS auditor is turned off, not configured (issue #541).
    assert response.headers.get("X-XSS-Protection") == "0"
    assert "max-age=31536000" in response.headers.get("Strict-Transport-Security", "")
    assert response.headers.get("Content-Security-Policy").startswith(
        "default-src 'none'; frame-ancestors 'none'"
    )
    assert response.headers.get("Referrer-Policy") == "no-referrer"
    assert response.headers.get("Cross-Origin-Opener-Policy") == "same-origin"


def test_cors_origins_configured(test_client):
    """Verify CORS origins are configured from settings."""
    from config import settings

    # Should have specific origins, not wildcard
    assert settings.CORS_ORIGINS != "*"
    origins = [o.strip() for o in settings.CORS_ORIGINS.split(",")]
    assert len(origins) > 0


def test_health_check_not_rate_limited(test_client):
    """Verify health check endpoint is accessible."""
    response = test_client.get("/health")
    assert response.status_code == 200
    # Degraded is still up: the suite runs with tests off (issue #766).
    assert response.json()["status"] in ("healthy", "degraded")


def test_security_headers_on_error_responses(test_client):
    """Verify security headers are present even on error responses."""
    response = test_client.get("/nonexistent-endpoint")

    assert response.headers.get("X-Content-Type-Options") == "nosniff"
    assert response.headers.get("X-Frame-Options") == "DENY"


# -- the request budget -----------------------------------------------------


@pytest.fixture()
def budget(monkeypatch):
    """The whole API's budget at three requests a minute."""
    monkeypatch.setattr(settings, "RATE_LIMIT_DEFAULT", "3/minute")


@pytest.fixture()
def signing_key(monkeypatch):
    key = secrets.token_urlsafe(48)
    monkeypatch.setattr(auth_tokens, "_configured_key", lambda: key)


def _codes(client, count, path="/v1/standards", **kwargs):
    return [client.get(path, **kwargs).status_code for _ in range(count)]


def _person(session) -> dict:
    user = User(
        email=f"b-{secrets.token_hex(4)}@example.com", full_name="B", password_hash="x"
    )
    session.add(user)
    session.commit()
    token = auth_tokens.create_access_token(user_id=user.id, email=user.email)
    return {"Authorization": f"Bearer {token}"}


def test_the_budget_ends_in_a_429_that_says_when_to_ask_again(test_client, budget):
    assert _codes(test_client, 3) == [200, 200, 200]
    refused = test_client.get(
        "/v1/standards", headers={"Origin": "http://localhost:5173"}
    )
    assert refused.status_code == 429
    wait = int(refused.headers["Retry-After"])
    assert 1 <= wait <= 60
    detail = refused.json()["detail"]
    assert (detail["code"], detail["scope"]) == ("rate_limited", "api")
    assert detail["retry_after_seconds"] == wait
    # A browser on the frontend's origin can read it, and the baseline holds.
    assert refused.headers["Access-Control-Allow-Origin"] == "http://localhost:5173"
    assert "Retry-After" in refused.headers["Access-Control-Expose-Headers"]
    assert refused.headers["X-Content-Type-Options"] == "nosniff"


def test_one_budget_covers_every_path(test_client, budget):
    paths = ["/v1/standards", "/v1/capabilities", "/v1/no-such-route", "/v1/models"]
    assert [test_client.get(path).status_code for path in paths][-1] == 429


def test_only_the_probes_are_named_as_probes():
    assert all(map(rate_limit.is_probe, ("/health", "/health/ready", "/metrics")))
    assert not any(map(rate_limit.is_probe, ("/healthy", "/v1/health", "/metrics/x")))


def test_probes_and_preflights_are_not_counted(test_client, budget):
    for _ in range(5):
        for probe in ("/health", "/health/live", "/health/deep", "/metrics"):
            assert test_client.get(probe).status_code == 200
        # Not ready here (no broker), and never refused for asking.
        assert test_client.get("/health/ready").status_code in (200, 503)
        preflight = test_client.options(
            "/v1/standards",
            headers={
                "Origin": "http://localhost:5173",
                "Access-Control-Request-Method": "GET",
            },
        )
        assert preflight.status_code == 200
    assert _codes(test_client, 4) == [200, 200, 200, 429]


def test_people_behind_one_address_have_a_budget_each(
    test_client, sqlite_session, budget, signing_key
):
    ana, ben = _person(sqlite_session), _person(sqlite_session)
    assert _codes(test_client, 4, headers=ana) == [200, 200, 200, 429]
    assert _codes(test_client, 4, headers=ben) == [200, 200, 200, 429]
    assert _codes(test_client, 1) == [200]  # nor is the address spent


def test_a_credential_that_does_not_verify_counts_on_the_address(
    test_client, budget, signing_key
):
    codes = [
        _codes(test_client, 1, headers={"Authorization": f"Bearer {value}"})[0]
        for value in ("a.b.c", api_tokens.PREFIX + "x", "another", "one-more")
    ]
    assert codes == [200, 200, 200, 429]


def test_an_accepted_api_token_has_its_own_budget(
    test_client, sqlite_session, budget, signing_key, monkeypatch
):
    monkeypatch.setattr(settings, "AUTH_REQUIRED", True)
    company = Company(company_name=f"C {secrets.token_hex(3)}", autonomy_level=2)
    sqlite_session.add(company)
    sqlite_session.commit()
    _, raw = api_tokens.create_token(sqlite_session, company.id, "ci", role="Viewer")
    headers = {"Authorization": f"Bearer {raw}"}
    path = f"/v1/inbox?company_id={company.id}"
    # The first request is counted on the address: the token is not known yet.
    assert _codes(test_client, 5, path, headers=headers) == [200] * 4 + [429]
    assert _codes(test_client, 3) == [200, 200, 429]


def test_an_owner_actions_own_calls_are_not_counted(test_client, budget):
    from main import app

    async def call():
        sent = []

        async def send(message):
            sent.append(message)

        scope = _http_scope("/v1/standards")
        scope[SCOPE_KEY] = InProcessPrincipal(1, 1, lambda: True)
        await app(scope, _no_body, send)
        return sent[0]["status"]

    assert [asyncio.run(call()) for _ in range(5)] == [200] * 5


def test_github_deliveries_are_counted_on_their_address(
    test_client, budget, monkeypatch
):
    codes = []
    for _ in range(4):
        body = b"{}"
        signature = hmac.new(b"other", body, hashlib.sha256).hexdigest()
        codes.append(
            test_client.post(
                "/v1/integrations/github/webhook",
                content=body,
                headers={
                    "X-Hub-Signature-256": f"sha256={signature}",
                    "X-GitHub-Event": "ping",
                },
            ).status_code
        )
    assert 429 not in codes[:3] and codes[3] == 429


def _http_scope(path: str, query: bytes = b"") -> dict:
    return {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "root_path": "",
        "query_string": query,
        "headers": [(b"host", b"testserver")],
        "client": ("198.51.100.7", 1234),
        "server": ("testserver", 80),
    }


async def _no_body():
    return {"type": "http.request", "body": b"", "more_body": False}


def test_the_event_stream_arrives_event_by_event(test_client, budget):
    """The Glassroom stream through the whole application: its start and each
    event reach the client as they are produced, for as long as it is open."""
    from main import app
    from routers.agents import publish_sse_event

    async def scenario():
        messages: asyncio.Queue = asyncio.Queue()
        gone = asyncio.Event()
        asked = False

        async def receive():
            nonlocal asked
            if not asked:
                asked = True
                return await _no_body()
            await gone.wait()
            return {"type": "http.disconnect"}

        async def body(marker: str) -> None:
            while True:
                message = await asyncio.wait_for(messages.get(), timeout=5)
                assert message["type"] == "http.response.body"
                if marker.encode() in message["body"]:
                    return

        scope = _http_scope("/v1/glassroom/stream", b"sprint_id=954")
        stream = asyncio.create_task(app(scope, receive, messages.put))
        start = await asyncio.wait_for(messages.get(), timeout=5)
        assert (start["type"], start["status"]) == ("http.response.start", 200)
        await body("stream.connected")
        # Published only now: what came before was not held back for it.
        for number in range(5):
            await publish_sse_event("954", json.dumps({"message": f"event-{number}"}))
            await body(f"event-{number}")
        gone.set()
        await asyncio.wait_for(stream, timeout=5)

    asyncio.run(scenario())


def test_an_empty_budget_is_none_and_a_malformed_one_is_refused(
    test_client, monkeypatch
):
    monkeypatch.setattr(settings, "RATE_LIMIT_DEFAULT", "")
    assert _codes(test_client, 5) == [200] * 5
    with pytest.raises(ValueError, match="RATE_LIMIT_DEFAULT"):
        rate_limit.parse_budget("1200 a minute")


def test_a_failing_counter_storage_does_not_stop_the_api(
    test_client, budget, monkeypatch
):
    from security import limiter

    def unreachable(*_args, **_kwargs):
        raise StorageError(ConnectionError("storage"))

    monkeypatch.setattr(limiter.limiter, "hit", unreachable)
    assert _codes(test_client, 5) == [200] * 5
