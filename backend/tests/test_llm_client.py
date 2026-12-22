"""The proxy client: what it sends, how long it waits, and when it asks again."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from typing import ClassVar

import httpx
import pytest
import requests
from config import settings

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

import llm_proxy_client
from llm_proxy_client import DEFAULT_TIMEOUT_SECONDS, LLMProxyClient


class _Response:
    def __init__(self, status: int, body: dict):
        self.status_code = status
        self.ok = status < 400
        self._body = body
        self.text = str(body)

    def json(self):
        return self._body


def _posting(monkeypatch, answers):
    """Fake ``requests.post`` answering in order; records every call."""
    calls: list[dict] = []

    def post(url, json=None, headers=None, timeout=None):
        calls.append({"url": url, "json": json, "headers": headers, "timeout": timeout})
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(llm_proxy_client.requests, "post", post)
    monkeypatch.setattr(llm_proxy_client.time, "sleep", lambda s: None)
    return calls


def test_the_default_wait_covers_the_proxy_s_upstream_budget(monkeypatch):
    """A client that gives up before the proxy does discards an answer the
    provider has already billed; the default follows the proxy's budget."""
    monkeypatch.setattr(settings, "LLM_UPSTREAM_TIMEOUT_SECONDS", 300.0)
    assert llm_proxy_client.read_timeout_seconds() == 315.0
    assert LLMProxyClient("http://p").timeout == 315.0
    monkeypatch.setattr(settings, "LLM_UPSTREAM_TIMEOUT_SECONDS", 200.0)
    assert LLMProxyClient("http://p").timeout == 215.0
    monkeypatch.setattr(settings, "LLM_UPSTREAM_TIMEOUT_SECONDS", "not a number")
    assert LLMProxyClient("http://p").timeout == 315.0


def test_max_tokens_travels_only_when_set(monkeypatch):
    monkeypatch.setattr(settings, "LLM_THINKING", "auto")
    ok = {"choices": [{"message": {"content": "hi"}}]}
    calls = _posting(
        monkeypatch, [_Response(200, ok), _Response(200, ok), _Response(200, ok)]
    )
    client = LLMProxyClient("http://p")
    client.max_retries = 0

    client.chat([{"role": "user", "content": "q"}], model="m", role="QA")
    assert "max_tokens" not in calls[0]["json"]

    client.max_tokens = 600
    client.chat([{"role": "user", "content": "q"}], model="m", role="QA")
    assert calls[1]["json"]["max_tokens"] == 600

    client.chat([{"role": "user", "content": "q"}], model="m", role="QA", max_tokens=50)
    assert calls[2]["json"]["max_tokens"] == 50, (
        "an explicit cap wins over the client's"
    )
    assert calls[2]["timeout"] == DEFAULT_TIMEOUT_SECONDS


def test_every_call_names_its_thinking_mode(monkeypatch):
    """DeepSeek thinks when the field is absent: no call leaves it absent."""
    monkeypatch.setattr(settings, "LLM_THINKING", "auto")
    monkeypatch.setattr(settings, "LLM_THINKING_RESERVE_TOKENS", 16384)
    ok = {"choices": [{"message": {"content": "hi"}}]}
    calls = _posting(monkeypatch, [_Response(200, ok) for _ in range(3)])
    client = LLMProxyClient("http://p")
    client.max_tokens = 4096

    client.chat([{"role": "user", "content": "q"}], model="m", role="Architect")
    client.chat([{"role": "user", "content": "q"}], model="m", role="QA")
    client.structured = True
    client.chat([{"role": "user", "content": "q"}], model="m", role="PO")

    reasoning, plain, structured = (c["json"] for c in calls)
    assert reasoning["thinking"] == {"type": "enabled"}
    assert reasoning["max_tokens"] == 4096 + 16384, "room for the reasoning on top"
    assert plain["thinking"] == {"type": "disabled"}
    assert plain["max_tokens"] == 4096
    assert structured["thinking"] == {"type": "disabled"}
    assert structured["max_tokens"] == 4096
    assert calls[2]["headers"]["X-LLM-Purpose"] == "structured"
    assert calls[0]["headers"]["X-LLM-Purpose"] == "free"


def test_a_read_timeout_is_named_and_not_sent_again(monkeypatch):
    """The proxy received it and may still be billing it: no second call."""
    calls = _posting(monkeypatch, [requests.ReadTimeout("Read timed out.")])

    result = LLMProxyClient("http://p").chat(
        [{"role": "user", "content": "q"}], model="m"
    )

    assert len(calls) == 1
    assert result["ok"] is False and result["reason"] == "proxy_read_timeout"
    assert result["error"].startswith("proxy_read_timeout: ")


def test_a_connection_the_proxy_dropped_is_named_and_not_sent_again(monkeypatch):
    """A proxy worker killed mid-call closes the connection: a named error."""
    dropped = requests.ConnectionError(
        "('Connection aborted.', RemoteDisconnected('Remote end closed connection without response'))"
    )
    calls = _posting(monkeypatch, [dropped])

    result = LLMProxyClient("http://p").chat(
        [{"role": "user", "content": "q"}], model="m"
    )

    assert len(calls) == 1
    assert result["reason"] == "proxy_connection_lost"


def test_an_error_the_proxy_answered_is_not_sent_again(monkeypatch):
    """The proxy already spent the upstream call and its fallbacks on it."""
    calls = _posting(
        monkeypatch,
        [_Response(502, {"error": "upstream_error", "detail": {"status": 500}})],
    )
    client = LLMProxyClient("http://p")
    assert client.max_retries == 2

    result = client.chat([{"role": "user", "content": "q"}], model="m")

    assert len(calls) == 1
    assert result["ok"] is False and result["status_code"] == 502


def test_a_request_that_never_reached_the_proxy_is_retried(monkeypatch):
    ok = {"choices": [{"message": {"content": "hi"}}]}
    calls = _posting(
        monkeypatch,
        [
            requests.ConnectionError(
                "Failed to establish a new connection: [Errno 111] Connection refused"
            ),
            _Response(200, ok),
        ],
    )
    client = LLMProxyClient("http://p")

    assert client.chat([{"role": "user", "content": "q"}], model="m") == ok
    assert len(calls) == 2


@pytest.mark.parametrize("status", [429, 500, 503])
def test_no_status_is_retried(monkeypatch, status):
    calls = _posting(monkeypatch, [_Response(status, {"error": "x"})])
    LLMProxyClient("http://p").chat([{"role": "user", "content": "q"}], model="m")
    assert len(calls) == 1


def test_tool_choice_travels_with_the_tools_only(monkeypatch):
    """The tool loop's last request keeps its tools with ``tool_choice: none``
    (issue #938); without tools there is no choice to send."""
    ok = {"choices": [{"message": {"content": "hi"}}]}
    calls = _posting(monkeypatch, [_Response(200, ok), _Response(200, ok)])
    client = LLMProxyClient("http://p")
    tools = [{"type": "function", "function": {"name": "t", "parameters": {}}}]
    asked = [{"role": "user", "content": "q"}]
    client.chat(asked, model="m", role="QA", tools=tools, tool_choice="none")
    assert calls[0]["json"]["tools"] == tools
    assert calls[0]["json"]["tool_choice"] == "none"
    client.chat(asked, model="m", role="QA", tool_choice="none")
    assert "tool_choice" not in calls[1]["json"] and "tools" not in calls[1]["json"]


# --- the token shared with the proxy (issue #951) -----------------------------

SHARED = "shared-with-the-proxy"
HELLO = [{"role": "user", "content": "q"}]


class _AsyncClient:
    """Fake ``httpx.AsyncClient`` answering a chat; records the headers sent."""

    sent: ClassVar[list[dict]] = []

    def __init__(self, **_):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return False

    async def post(self, url, json=None, headers=None):
        self.sent.append(dict(headers or {}))
        body = {"choices": [{"message": {"content": "hi"}}]}
        return httpx.Response(200, json=body, request=httpx.Request("POST", url))


@pytest.fixture
def async_sent(monkeypatch):
    monkeypatch.setattr(_AsyncClient, "sent", [])
    monkeypatch.setattr(httpx, "AsyncClient", _AsyncClient)
    return _AsyncClient.sent


@pytest.mark.parametrize("configured", [SHARED, f" {SHARED} ", ""])
def test_every_call_of_the_client_sends_the_internal_token(
    monkeypatch, async_sent, configured
):
    monkeypatch.setattr(settings, "LLM_PROXY_INTERNAL_TOKEN", configured)
    answers = [
        _Response(200, {"choices": [{"message": {"content": "hi"}}]}),
        _Response(200, {"data": [{"embedding": [0.1]}], "model": "m"}),
    ]
    for answer in answers:
        answer.raise_for_status = lambda: None
    calls = _posting(monkeypatch, answers)
    got = []

    def get(url, headers=None, timeout=None):
        got.append(headers or {})
        raise requests.ConnectionError("down")

    monkeypatch.setattr(llm_proxy_client.requests, "get", get)
    client = LLMProxyClient("http://p")
    client.chat(HELLO, model="m")
    client.embed("text")
    client.get_available_models()
    asyncio.run(client.chat_async(HELLO, model="m"))

    sent = [c["headers"] for c in calls] + got + async_sent
    assert len(sent) == 4
    expected = SHARED if configured else None
    assert [h.get("X-Internal-Token") for h in sent] == [expected] * 4


def test_the_agents_model_sends_the_internal_token(monkeypatch):
    from services.models.model_factory import AgentRole, ModelFactory

    monkeypatch.setattr(settings, "LLM_PROXY_INTERNAL_TOKEN", SHARED)
    monkeypatch.setattr(ModelFactory, "_model_cache", {})
    model = ModelFactory.get_model(AgentRole.ENGRAM_PROCESSOR)
    assert model.default_headers["X-Internal-Token"] == SHARED


def test_the_support_chat_sends_the_internal_token(monkeypatch, async_sent):
    from routers.support import support_chat
    from schemas import SupportChatRequest

    monkeypatch.setattr(settings, "LLM_PROXY_INTERNAL_TOKEN", SHARED)
    asyncio.run(support_chat(SupportChatRequest(messages=HELLO)))
    assert [h["X-Internal-Token"] for h in async_sent] == [SHARED]
