"""
The proxy against a real upstream that misbehaves on the wire (issue #916).

``fault_server.FaultServer`` is a real HTTP server; the proxy's DeepSeek URL
points at it and ``requests`` talks to it over a socket, so resets, stalls, a
clean end without ``[DONE]`` and slow bodies take the same path they take in
production. Each test pins what the proxy does: the named failure, whether
the fallback model (DeepSeek Pro -> Flash, same server) is tried, the tokens
charged, and how long the call took against its budget.

Bugs these tests found (fixed with them): a non-streamed body that stalled
after its first bytes ran to twice the budget, since the socket's read timeout
restarts at every byte (``upstream._Deadline``); a company connection's failure
lost its ``reason`` and billed tokens (``connections.call``).
"""

import base64
import json
import time
from contextlib import contextmanager

import pytest
from fault_server import FaultServer, Step, completion

TOKEN = "fault-internal-token"
MESSAGES = [{"role": "user", "content": "Write a function"}]


@pytest.fixture()
def faults(proxy, monkeypatch):
    """``with faults([...], budget=10, idle=1) as (server, call):`` and ``call()`` -> (status, body, seconds)."""
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.delenv(name, raising=False)
    charged: list[int] = []
    monkeypatch.setattr(proxy, "track_usage_in_db", lambda bu_id, tokens: charged.append(tokens))
    client = proxy.app.test_client()

    @contextmanager
    def serve(script, *, budget=10.0, idle=1.0, streaming=True):
        monkeypatch.setattr(proxy, "LLM_UPSTREAM_TIMEOUT_SECONDS", budget)
        monkeypatch.setattr(proxy, "LLM_STREAM_IDLE_TIMEOUT_SECONDS", idle)
        monkeypatch.setattr(proxy, "LLM_UPSTREAM_STREAMING", streaming)
        with FaultServer(script) as server:
            monkeypatch.setattr(proxy, "DEEPSEEK_PROXY_URL", server.base_url)

            def call(model="deepseek-v4-pro", headers=None):
                start = time.monotonic()
                resp = client.post("/v1/chat/completions", json={"model": model, "messages": MESSAGES},
                                   headers=headers or {})
                return resp.status_code, resp.get_json(), time.monotonic() - start

            server.charged = charged
            yield server, call
            assert server.exhausted == 0, "the proxy made more upstream calls than the script has"

    return serve


def _served(body: dict) -> dict:
    """The answer as the provider gave it, without what the proxy adds."""
    added = ("served_model", "provider", "requested_model", "fallback_from", "usage_status")
    return {k: v for k, v in body.items() if k not in added}


# --- the stream is read back into the same answer ---

@pytest.mark.parametrize("step", [
    Step("success"),
    Step("success", reasoning="first think, then answer", pieces=4),
    Step("success", text="", finish_reason="tool_calls", tool_calls=[
        {"id": "call_1", "type": "function", "function": {"name": "read_file", "arguments": '{"path": "a.py"}'}},
        {"id": "call_2", "type": "function", "function": {"name": "list_dir", "arguments": '{"path": "."}'}},
    ]),
], ids=["text", "reasoning", "tool_calls"])
def test_a_streamed_answer_is_the_same_answer_as_a_plain_one(faults, step):
    with faults([step], streaming=False) as (_, call):
        _, plain, _ = call()
    with faults([step]) as (server, call):
        status, streamed, _ = call()

    assert status == 200, streamed
    sent = server.received[0].body
    assert sent["stream"] is True and sent["stream_options"] == {"include_usage": True}
    assert _served(streamed) == _served(plain) == completion(step, "deepseek-v4-pro")
    assert streamed["usage"]["prompt_cache_hit_tokens"] == 6
    assert streamed["usage_status"] == "reported"
    assert server.charged == [14, 14]


def test_streaming_off_sends_a_plain_request(faults):
    with faults([Step("success")], streaming=False) as (server, call):
        status, _, _ = call()

    assert status == 200
    assert "stream" not in server.received[0].body
    assert "stream_options" not in server.received[0].body


# --- a stall is named and leaves budget for the fallback ---

@pytest.mark.parametrize("stall", [Step("stall", seconds=30), Step("stall_mid_stream", seconds=30)],
                         ids=["before_any_byte", "mid_stream"])
def test_a_stall_is_upstream_stalled_and_the_fallback_answers(faults, stall):
    with faults([stall, Step("success", text="from flash")], budget=10, idle=1) as (server, call):
        status, body, seconds = call()

    assert status == 200, body
    assert body["served_model"] == "deepseek-flash"
    assert body["choices"][0]["message"]["content"] == "from flash"
    assert body["fallback_from"]["reason"] == "upstream_stalled"
    assert seconds < 5, "a stall costs the idle timeout, not the budget"
    assert [r.body["model"] for r in server.received] == ["deepseek-v4-pro", "deepseek-flash"]


def test_a_stall_without_budget_left_for_a_fallback_is_named(faults):
    with faults([Step("stall", seconds=30)], budget=4, idle=1) as (_, call):
        status, body, seconds = call()

    assert status == 502
    assert body["reason"] == "upstream_stalled"
    assert body["message"].startswith("upstream_stalled:")
    assert seconds < 3


def test_keep_alive_comments_are_not_a_stall(faults):
    # 7 events, 0.4 s apart with a keep-alive comment before each: never 1 s silent.
    with faults([Step("trickle", seconds=0.4)], idle=1) as (server, call):
        status, body, _ = call()

    assert status == 200, body
    assert body["choices"][0]["message"]["content"] == "hello from the fault server"
    assert len(server.received) == 1


def test_a_steady_trickle_past_the_budget_is_upstream_timeout_on_time(faults):
    with faults([Step("trickle", seconds=0.5)], budget=1.5, idle=1) as (server, call):
        status, body, seconds = call()

    assert status == 502
    assert body["reason"] == "upstream_timeout"
    assert seconds < 2.5
    assert len(server.received) == 1, "a timeout is not retried: the budget is spent"


# --- the deadline holds without streaming too ---

def test_a_plain_body_that_stalls_late_stops_at_the_deadline(faults):
    # Bytes at 1.5 s, then silence: the socket's read timeout (the budget)
    # restarted at those bytes, and the call used to end at 3.5 s.
    with faults([Step("stall_mid_stream", seconds=30, delay=1.5)], budget=2, streaming=False) as (_, call):
        status, body, seconds = call()

    assert status == 502
    assert body["reason"] == "upstream_timeout"
    assert seconds < 2.8


def test_a_plain_call_has_no_idle_timeout(faults):
    # DeepSeek's non-streamed keep-alive: empty lines 0.7 s apart, idle 0.5 s.
    with faults([Step("trickle", seconds=0.7, pieces=2)], idle=0.5, streaming=False) as (_, call):
        status, body, _ = call()

    assert status == 200, body
    assert body["choices"][0]["message"]["content"] == "hello from the fault server"


# --- resets, a cut stream, empty answers, 429 and 5xx ---

@pytest.mark.parametrize("kind", ["reset_before_bytes", "reset_after_partial"])
@pytest.mark.parametrize("streaming", [True, False], ids=["streamed", "plain"])
def test_a_reset_is_retriable_and_its_partial_answer_is_dropped(faults, kind, streaming):
    with faults([Step(kind), Step("success", text="whole answer")], streaming=streaming) as (_, call):
        status, body, _ = call()

    assert status == 200, body
    assert body["served_model"] == "deepseek-flash"
    assert body["choices"][0]["message"]["content"] == "whole answer"
    assert body["fallback_from"]["status"] is None
    assert body["fallback_from"]["message"].startswith("request failed:")


def test_a_stream_that_ends_without_done_is_stream_closed_and_not_retried(faults):
    with faults([Step("eof_without_done"), Step("success")]) as (server, call):
        status, body, _ = call()

    assert status == 502
    assert body["reason"] == "stream_closed"
    assert len(server.received) == 1


def test_an_empty_streamed_answer_is_empty_content_and_its_tokens_are_charged(faults):
    with faults([Step("empty"), Step("success")]) as (server, call):
        status, body, _ = call()

    assert status == 200, body
    assert body["fallback_from"]["reason"] == "empty_content"
    assert body["fallback_from"]["failed_attempts_tokens"] == 14
    assert server.charged == [28]


def test_a_429_falls_back_at_once(faults):
    # The provider's Retry-After (7 s) is not waited for: the fallback is
    # another model, which that limit does not cover.
    with faults([Step("rate_limit"), Step("success")]) as (_, call):
        status, body, seconds = call()

    assert status == 200, body
    assert body["fallback_from"]["status"] == 429
    assert seconds < 5


def test_a_429_with_nowhere_to_fall_back_is_a_429(faults):
    with faults([Step("rate_limit"), Step("rate_limit")]) as (_, call):
        status, body, _ = call()

    assert status == 429
    assert [a["status"] for a in body["attempts"]] == [429, 429]


def test_a_5xx_falls_back(faults):
    with faults([Step("server_error", status=503), Step("success")]) as (_, call):
        status, body, _ = call()

    assert status == 200, body
    assert body["fallback_from"]["status"] == 503


# --- a company connection keeps the failure's name ---

def test_a_connection_failure_keeps_its_reason(faults, monkeypatch):
    monkeypatch.setenv("LLM_PROXY_INTERNAL_TOKEN", TOKEN)
    with faults([Step("stall", seconds=30)], budget=1.5) as (server, call):
        conn = base64.b64encode(json.dumps({"name": "acme", "base_url": server.base_url,
                                            "api_key": "company-value",
                                                "destination": {"operator_allowed": True}}).encode()).decode()
        status, body, seconds = call("company-model", {"X-Provider-Connection": conn,
                                                       "X-Internal-Token": TOKEN})

    assert status == 502
    assert body["reason"] == "upstream_timeout"
    assert seconds < 2.5
