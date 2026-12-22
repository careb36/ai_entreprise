"""A company's model provider connections (``routers/providers.py``,
``services/provider_connections.py``; issue #356, step 1): a Manager connects,
changes and removes them, a Viewer reads them, nobody outside the company
does; the key is encrypted at rest and never returned; an omitted key keeps
the stored one while the host stays the same and an empty one clears it; a
private host needs the operator (issue #955); the base URL is checked; the
validation lists the provider's models with the key and records the outcome,
which a later change to the key or URL clears."""

from __future__ import annotations

import httpx
import pytest
from config import settings
from egress_fakes import PUBLIC, FakeResolver
from factories import company as _company
from factories import enforcement  # noqa: F401 - the fixture, by name
from factories import member_headers as _member
from models import ProviderConnection
from services.models import provider_connections as connections
from services.models import provider_destination
from services.platform import egress
from test_ssrf_vectors import NAMES, VECTORS

pytestmark = pytest.mark.usefixtures("enforcement")


@pytest.fixture(autouse=True)
def resolver(monkeypatch):
    """No lookup leaves the test: every name is public unless it says so."""
    fake = FakeResolver()
    monkeypatch.setattr(egress, "RESOLVER", fake)
    return fake


def _url(company_id: int, suffix: str = "") -> str:
    return f"/v1/companies/{company_id}/providers{suffix}"


def test_a_manager_connects_a_provider_and_the_key_never_comes_back(
    sqlite_session, test_client
):
    company, other = _company(sqlite_session), _company(sqlite_session)
    manager = _member(sqlite_session, company.id, "Manager")
    viewer = _member(sqlite_session, company.id, "Viewer")
    outsider = _member(sqlite_session, other.id, "Manager")
    body = {
        "provider": "DeepSeek",
        "api_key": "sk-secret-123",
        "headers": {"X-Org": "acme"},
    }
    assert (
        test_client.post(_url(company.id), json=body, headers=viewer).status_code == 403
    )
    assert (
        test_client.post(_url(company.id), json=body, headers=outsider).status_code
        == 403
    )
    created = test_client.post(_url(company.id), json=body, headers=manager)
    assert created.status_code == 201, created.text
    data = created.json()
    assert data["provider"] == "deepseek" and data["name"] == "deepseek"
    assert data["base_url"] == "https://api.deepseek.com/v1"
    assert data["api_key_set"] is True and data["header_names"] == ["X-Org"]
    assert "sk-secret-123" not in created.text and "acme" not in created.text
    # Encrypted at rest (or at least prefixed, without a Fernet key).
    row = sqlite_session.get(ProviderConnection, data["id"])
    assert (
        row.api_key != "sk-secret-123"
        and connections.read_secrets(row)[0] == "sk-secret-123"
    )
    listed = test_client.get(_url(company.id), headers=viewer)
    assert listed.status_code == 200 and "sk-secret-123" not in listed.text
    assert [p["name"] for p in listed.json()["providers"]] == ["deepseek"]
    assert "deepseek" in listed.json()["known_providers"]
    assert test_client.get(_url(company.id), headers=outsider).status_code == 403
    # The same name twice is a conflict.
    again = test_client.post(_url(company.id), json=body, headers=manager)
    assert again.status_code == 409


def test_base_urls_and_headers_are_checked(sqlite_session, test_client, monkeypatch):
    company = _company(sqlite_session)
    manager = _member(sqlite_session, company.id, "Manager")
    cases = [
        ({"provider": "openai-compatible"}, "base_url is required"),
        ({"provider": "bad id!"}, "models.dev id"),
        ({"provider": "openai-compatible", "base_url": "ftp://x"}, "http(s)"),
        (
            {"provider": "openai-compatible", "base_url": "https://u:p@h/v1"},
            "credentials",
        ),
        ({"provider": "openai-compatible", "base_url": "https://h/v1?k=1"}, "query"),
        (
            {"provider": "deepseek", "headers": {"Authorization": "x"}},
            "set by La Fabrique",
        ),
        ({"provider": "deepseek", "headers": {"X-A": "a\nb"}}, "line break"),
    ]
    for body, message in cases:
        response = test_client.post(_url(company.id), json=body, headers=manager)
        assert response.status_code == 422 and message in response.text, body
    # A local server (Ollama, LM Studio), with no key, once the operator lists it.
    body = {
        "provider": "openai-compatible",
        "name": "Ollama",
        "base_url": "http://localhost:11434/v1/",
    }
    refused = test_client.post(_url(company.id), json=body, headers=manager)
    assert refused.status_code == 422 and "PROVIDER_PRIVATE_HOSTS" in refused.text
    monkeypatch.setattr(settings, "PROVIDER_PRIVATE_HOSTS", "localhost:11434")
    local = test_client.post(_url(company.id), json=body, headers=manager)
    assert local.status_code == 201, local.text
    assert local.json()["base_url"] == "http://localhost:11434/v1"
    assert local.json()["api_key_set"] is False


def test_an_omitted_key_is_kept_an_empty_one_cleared_and_a_change_resets_the_check(
    sqlite_session, test_client
):
    company, other = _company(sqlite_session), _company(sqlite_session)
    manager = _member(sqlite_session, company.id, "Manager")
    viewer = _member(sqlite_session, company.id, "Viewer")
    created = test_client.post(
        _url(company.id),
        json={"provider": "openrouter", "api_key": "k1"},
        headers=manager,
    ).json()
    pid = created["id"]
    row = sqlite_session.get(ProviderConnection, pid)
    row.validation_ok, row.validation_detail = True, "3 models listed"
    sqlite_session.add(row)
    sqlite_session.commit()
    renamed = test_client.patch(
        _url(company.id, f"/{pid}"),
        json={"name": "Router", "enabled": False},
        headers=manager,
    ).json()
    assert renamed["name"] == "Router" and renamed["enabled"] is False
    assert renamed["api_key_set"] is True and renamed["validation_ok"] is True
    cleared = test_client.patch(
        _url(company.id, f"/{pid}"), json={"api_key": ""}, headers=manager
    ).json()
    assert cleared["api_key_set"] is False and cleared["validation_ok"] is None
    assert (
        test_client.patch(
            _url(company.id, f"/{pid}"), json={"name": "x"}, headers=viewer
        ).status_code
        == 403
    )
    # Another company's id is not found through this company.
    assert (
        test_client.patch(
            _url(other.id, f"/{pid}"),
            json={"name": "x"},
            headers=_member(sqlite_session, other.id, "Manager"),
        ).status_code
        == 404
    )
    assert (
        test_client.delete(_url(company.id, f"/{pid}"), headers=viewer).status_code
        == 403
    )
    assert (
        test_client.delete(_url(company.id, f"/{pid}"), headers=manager).status_code
        == 204
    )
    assert test_client.get(_url(company.id), headers=viewer).json()["providers"] == []


def _row(**kw) -> ProviderConnection:
    row = ProviderConnection(
        company_id=1, provider="deepseek", name="d", base_url="https://api.example/v1"
    )
    connections.set_secrets(row, kw.get("api_key", "sk-1"), kw.get("headers"))
    return row


def test_the_validation_lists_models_with_the_key_and_records_the_outcome():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        # Sent to the checked address, as the host the connection names.
        seen["url"] = (request.url.host, request.headers["host"], request.url.path)
        seen["sni"] = request.extensions.get("sni_hostname")
        seen["auth"] = request.headers.get("authorization")
        seen["org"] = request.headers.get("x-org")
        return httpx.Response(
            200, json={"data": [{"id": "deepseek-v4-pro"}, {"id": "deepseek-flash"}]}
        )

    row = _row(headers={"X-Org": "acme"})
    result = connections.validate(row, transport=httpx.MockTransport(handler))
    assert seen == {
        "url": (PUBLIC, "api.example", "/v1/models"),
        "sni": "api.example",
        "auth": "Bearer sk-1",
        "org": "acme",
    }
    assert result["ok"] is True and result["models"] == [
        "deepseek-flash",
        "deepseek-v4-pro",
    ]
    assert row.validation_ok is True and row.validated_at is not None
    assert row.validation_detail == "2 models listed"


@pytest.mark.parametrize(
    ("response", "detail"),
    [
        (httpx.Response(401, json={}), "refused the key (401)"),
        (httpx.Response(500, text="boom"), "answered 500"),
        (httpx.Response(200, text="not json"), "not a model list"),
    ],
)
def test_a_failed_validation_says_why(response, detail):
    row = _row()
    result = connections.validate(
        row, transport=httpx.MockTransport(lambda r: response)
    )
    assert result["ok"] is False and detail in result["detail"]
    assert row.validation_ok is False and "sk-1" not in result["detail"]


def test_an_unreachable_provider_and_a_keyless_one():
    def down(request):
        raise httpx.ConnectError("refused", request=request)

    row = _row()
    result = connections.validate(row, transport=httpx.MockTransport(down))
    assert result["ok"] is False and "could not reach" in result["detail"]
    keyless = _row(api_key="")
    seen = {}

    def ok(request):
        seen["auth"] = request.headers.get("authorization")
        return httpx.Response(200, json={"data": []})

    assert (
        connections.validate(keyless, transport=httpx.MockTransport(ok))["ok"] is True
    )
    assert seen["auth"] is None


def test_the_validate_route_records_and_needs_a_manager(
    sqlite_session, test_client, monkeypatch
):
    company = _company(sqlite_session)
    manager = _member(sqlite_session, company.id, "Manager")
    viewer = _member(sqlite_session, company.id, "Viewer")
    pid = test_client.post(
        _url(company.id), json={"provider": "deepseek", "api_key": "k"}, headers=manager
    ).json()["id"]
    real = connections.validate
    monkeypatch.setattr(
        connections,
        "validate",
        lambda row: real(
            row,
            transport=httpx.MockTransport(
                lambda r: httpx.Response(200, json={"data": [{"id": "m"}]})
            ),
        ),
    )
    assert (
        test_client.post(
            _url(company.id, f"/{pid}/validate"), headers=viewer
        ).status_code
        == 403
    )
    checked = test_client.post(_url(company.id, f"/{pid}/validate"), headers=manager)
    assert checked.status_code == 200, checked.text
    assert checked.json()["ok"] is True and checked.json()["models"] == ["m"]
    assert checked.json()["provider"]["validation_ok"] is True


def test_a_new_host_clears_the_key_unless_it_is_sent_again(sqlite_session, test_client):
    company = _company(sqlite_session)
    manager = _member(sqlite_session, company.id, "Manager")
    created = test_client.post(
        _url(company.id),
        json={
            "provider": "openai-compatible",
            "name": "Router",
            "base_url": "https://one.example/v1",
            "api_key": "k1",
            "headers": {"X-Org": "acme"},
        },
        headers=manager,
    ).json()

    def patch(**body) -> dict:
        response = test_client.patch(
            _url(company.id, f"/{created['id']}"), json=body, headers=manager
        )
        assert response.status_code == 200, response.text
        sqlite_session.expire_all()
        return response.json()

    def stored():
        return connections.read_secrets(
            sqlite_session.get(ProviderConnection, created["id"])
        )

    same_host = patch(base_url="https://one.example/api/v2")
    assert same_host["secrets_cleared"] == [] and stored() == ("k1", {"X-Org": "acme"})

    moved = patch(base_url="https://two.example/v1")
    assert moved["secrets_cleared"] == ["api_key", "headers"]
    assert moved["api_key_set"] is False and moved["header_names"] == []
    assert stored() == (None, {})

    # Sent again in the same request: kept, and only what was sent.
    patch(api_key="k2", headers={"X-Org": "acme"})
    again = patch(base_url="https://three.example/v1", api_key="k3")
    assert again["secrets_cleared"] == ["headers"] and stored() == ("k3", {})

    # Another port or scheme is another receiver.
    for url in ("https://three.example:8443/v1", "http://three.example:8443/v1"):
        assert patch(base_url=url)["secrets_cleared"] == ["api_key"]
        patch(api_key="k4")


@pytest.mark.parametrize(
    "base_url",
    [
        "http://localhost:11434/v1",
        "http://127.0.0.1:11434/v1",
        "http://[::1]:11434/v1",
        "http://192.168.1.20/v1",
        "http://host.docker.internal:11434/v1",
        "http://ollama:11434/v1",
    ],
)
def test_a_private_host_is_the_operators_to_allow(base_url, monkeypatch):
    with pytest.raises(connections.ProviderConfigError, match="PROVIDER_PRIVATE_HOSTS"):
        connections.check_address(base_url)
    host = httpx.URL(base_url).host
    literal = f"[{host}]" if ":" in host else host
    monkeypatch.setattr(
        settings, "PROVIDER_PRIVATE_HOSTS", f"other, {literal}:x, {literal}"
    )
    connections.check_address(base_url)


def test_a_name_that_resolves_inward_is_not_sent_the_key(resolver, monkeypatch):
    resolver.names["api.example"] = ["10.0.0.5"]
    calls = []
    transport = httpx.MockTransport(
        lambda r: calls.append(r) or httpx.Response(200, json={"data": []})
    )
    row = _row()
    refused = connections.validate(row, transport=transport)
    assert refused["ok"] is False and "PROVIDER_PRIVATE_HOSTS" in refused["detail"]
    assert calls == []
    # Another port of a listed host is not listed.
    monkeypatch.setattr(settings, "PROVIDER_PRIVATE_HOSTS", "api.example:8443")
    assert connections.validate(row, transport=transport)["ok"] is False
    monkeypatch.setattr(settings, "PROVIDER_PRIVATE_HOSTS", "api.example:443")
    assert connections.validate(row, transport=transport)["ok"] is True


def test_a_redirect_is_an_answer_not_a_new_address():
    calls = []

    def handler(request):
        calls.append(str(request.url))
        return httpx.Response(307, headers={"Location": "http://192.168.1.20/"})

    result = connections.validate(_row(), transport=httpx.MockTransport(handler))
    assert result["ok"] is False and "answered 307" in result["detail"]
    assert len(calls) == 1


@pytest.mark.parametrize("host", VECTORS)
def test_no_spelling_of_a_private_address_is_called(host, resolver):
    resolver.names.update(NAMES)
    with pytest.raises(provider_destination.DestinationRefused):
        provider_destination.for_proxy(f"http://{host}/v1")
