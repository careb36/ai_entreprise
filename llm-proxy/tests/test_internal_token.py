"""The shared internal token (``internal_token.py``, issue #951): when it is
configured every route but ``/health`` asks for it; empty, the routes answer
as before and the proxy says so once at start."""

import importlib.util
from pathlib import Path
from types import SimpleNamespace

import internal_token
import pytest
from conftest import openai_ok, proxy_module

SHARED = "shared-with-the-backend"
CHAT = {"model": "deepseek-flash", "messages": [{"role": "user", "content": "hi"}]}
ROUTES = sorted(
    (method, rule.rule)
    for rule in proxy_module.app.url_map.iter_rules()
    for method in rule.methods
    if rule.endpoint != "static" and rule.rule != "/health"
)


@pytest.fixture()
def token(monkeypatch):
    monkeypatch.setenv("LLM_PROXY_INTERNAL_TOKEN", SHARED)
    return SHARED


def test_the_routes_checked_are_the_proxys():
    assert {("POST", "/v1/chat/completions"), ("POST", "/v1/embeddings"), ("GET", "/v1/models"),
            ("GET", "/v1/providers")} <= set(ROUTES)


@pytest.mark.parametrize(("method", "path"), ROUTES)
@pytest.mark.parametrize("headers", [{}, {"X-Internal-Token": ""}, {"X-Internal-Token": "other"},
                                     {"X-Internal-Token": "señal"}])
def test_every_route_asks_for_the_token(client, upstream, token, method, path, headers):
    resp = client.open(path, method=method, json=CHAT if method == "POST" else None, headers=headers)
    assert resp.status_code == 403
    if method != "HEAD":
        assert resp.get_json()["error"] == "internal_token_required"
    assert upstream.calls == []


def test_a_path_the_proxy_does_not_serve_asks_too(client, token):
    assert client.get("/v1/nothing").status_code == 403
    assert client.get("/health/more").status_code == 403


def test_with_the_token_the_routes_answer(client, upstream, token):
    upstream.set("deepseek", openai_ok("hello"))
    headers = {"X-Internal-Token": token}
    assert client.post("/v1/chat/completions", json=CHAT, headers=headers).status_code == 200
    assert client.get("/v1/models", headers=headers).status_code == 200
    assert client.get("/v1/providers", headers=headers).status_code == 200


def test_health_stays_open(client, token):
    assert client.get("/health").status_code == 200


@pytest.mark.parametrize("value", [None, "", "  "])
def test_without_a_configured_token_the_routes_answer_as_before(client, monkeypatch, value):
    if value is None:
        monkeypatch.delenv("LLM_PROXY_INTERNAL_TOKEN", raising=False)
    else:
        monkeypatch.setenv("LLM_PROXY_INTERNAL_TOKEN", value)
    assert client.get("/v1/providers").status_code == 200


@pytest.mark.parametrize(("value", "lines"), [("", [internal_token.UNSET_WARNING]), (SHARED, [])])
def test_gunicorns_master_warns_once_when_it_is_empty(monkeypatch, value, lines):
    monkeypatch.setenv("LLM_PROXY_INTERNAL_TOKEN", value)
    path = Path(__file__).resolve().parents[1] / "gunicorn.conf.py"
    spec = importlib.util.spec_from_file_location("gunicorn_conf_token", path)
    conf = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(conf)
    said = []
    conf.on_starting(SimpleNamespace(log=SimpleNamespace(warning=said.append)))
    assert said == lines
