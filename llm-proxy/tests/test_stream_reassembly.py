"""
Reading an OpenAI-compatible event stream back into the plain answer
(``sse.py``, issue #916), the streaming settings (``timeouts.py``) and which
providers are asked to stream (``providers.py``). No socket here; the proxy
against a real misbehaving server is ``test_upstream_faults.py``.
"""

import json

import providers
import pytest
import sse
import timeouts
import upstream
from conftest import FakeResponse
from fault_server import Step, as_sse, completion

TOOL_CALLS = [
    {"id": "call_1", "type": "function", "function": {"name": "read_file", "arguments": '{"path": "a.py"}'}},
]


def _read(events: list[bytes], size: int | None = None) -> dict:
    """*events* fed to the decoder in pieces of *size* bytes (whole, by default)."""
    raw = b"".join(events)
    pieces = [raw] if size is None else [raw[i:i + size] for i in range(0, len(raw), size)]
    decoder, assembler = sse.EventDecoder(), sse.Assembler()
    for piece in pieces:
        for data in decoder.feed(piece):
            assembler.add_data(data)
    return assembler.answer()


@pytest.mark.parametrize("step", [
    Step("success", text="naïve café ✓ 漢字"),
    Step("success", reasoning="think " * 20, pieces=7),
    Step("success", text="", finish_reason="tool_calls", tool_calls=TOOL_CALLS),
    Step("success", finish_reason="length"),
], ids=["utf8", "reasoning", "tool_calls", "length"])
@pytest.mark.parametrize("size", [None, 1, 7])
def test_the_stream_reads_back_into_the_plain_answer(step, size):
    plain = completion(step, "deepseek-v4-pro")

    assert _read(as_sse(plain, step.pieces), size) == plain


def test_comments_crlf_and_multi_line_data_are_framed():
    chunk = {"choices": [{"index": 0, "delta": {"content": "hi"}, "finish_reason": "stop"}]}
    text = json.dumps(chunk)
    half = text.index("[") + 1  # data lines are joined with a newline: split between tokens
    raw = (": keep-alive\r\n\r\n" f"data: {text[:half]}\r\ndata:{text[half:]}\r\n\r\n" "data: [DONE]\r\n\r\n")

    answer = _read([raw.encode()])

    assert answer["choices"][0]["message"]["content"] == "hi"


def test_the_last_usage_is_kept():
    events = [
        b'data: {"choices": [{"index": 0, "delta": {"content": "a"}, "finish_reason": null}], "usage": null}\n\n',
        b'data: {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}], "usage": {"total_tokens": 3}}\n\n',
        b'data: {"choices": [], "usage": {"total_tokens": 5, "prompt_cache_hit_tokens": 2}}\n\n',
        b"data: [DONE]\n\n",
    ]

    assert _read(events)["usage"] == {"total_tokens": 5, "prompt_cache_hit_tokens": 2}


def test_a_refusal_is_read_back_for_the_stop_check():
    events = [b'data: {"choices": [{"index": 0, "delta": {"refusal": "I can\'t"}, "finish_reason": null}]}\n\n',
              b'data: {"choices": [{"index": 0, "delta": {}, "finish_reason": "content_filter"}]}\n\n']

    answer = _read(events)

    assert answer["choices"][0]["message"]["refusal"] == "I can't"
    with pytest.raises(upstream.UpstreamError) as caught:
        upstream.check_openai_answer("deepseek", "m", 200, answer)
    assert caught.value.reason == "content_refused"


def test_a_stop_without_done_is_complete_but_no_stop_and_no_done_is_stream_closed():
    stop = b'data: {"choices": [{"index": 0, "delta": {"content": "a"}, "finish_reason": "stop"}]}\n\n'
    assert _read([stop])["choices"][0]["finish_reason"] == "stop"

    cut = b'data: {"choices": [{"index": 0, "delta": {"content": "a"}, "finish_reason": null}]}\n\n'
    with pytest.raises(sse.StreamError) as caught:
        _read([cut, b"data: [DONE]"])  # an unterminated tail is not an event
    assert caught.value.reason == "stream_closed"
    assert not caught.value.retriable


def test_an_event_that_is_not_json_is_malformed():
    with pytest.raises(sse.StreamError) as caught:
        _read([b"data: {not json\n\n"])
    assert caught.value.message == "stream event is not JSON"
    assert not caught.value.retriable


class StreamResponse(FakeResponse):
    def __init__(self, chunks, content_type="text/event-stream", status_code=200):
        super().__init__(status_code, chunks=chunks)
        self.headers = {"Content-Type": content_type}


@pytest.fixture()
def post(monkeypatch):
    def run(response, idle_timeout=5.0):
        monkeypatch.setattr(upstream.requests, "post", lambda *a, **k: response)
        return upstream.post_upstream("deepseek", "m", "https://api.deepseek.com/v1/chat/completions",
                                      {}, {}, 5.0, idle_timeout=idle_timeout)
    return run


def test_post_upstream_reads_an_event_stream_byte_by_byte(post):
    plain = completion(Step("success", reasoning="why"), "m")
    raw = b"".join(as_sse(plain))

    status, body = post(StreamResponse([raw[i:i + 1] for i in range(len(raw))]))

    assert (status, body) == (200, plain)


def test_an_in_band_error_event_is_a_provider_error(post):
    error = b'data: {"error": {"message": "server overloaded", "type": "server_error"}}\n\n'

    with pytest.raises(upstream.UpstreamError) as caught:
        post(StreamResponse([error]))

    assert caught.value.message == "server overloaded"
    assert caught.value.status == 200


def test_a_provider_that_ignores_stream_is_read_as_json(post):
    plain = completion(Step("success"), "m")

    assert post(StreamResponse([json.dumps(plain).encode()], "application/json"))[1] == plain


def test_an_event_stream_without_its_content_type_is_still_read(post):
    plain = completion(Step("success"), "m")

    assert post(StreamResponse(as_sse(plain), "application/json"))[1] == plain


def test_a_cut_stream_reports_the_tokens_it_was_billed(post):
    events = [b'data: {"choices": [], "usage": {"total_tokens": 40}}\n\n']

    with pytest.raises(upstream.UpstreamError) as caught:
        post(StreamResponse(events))

    assert (caught.value.reason, caught.value.tokens, caught.value.retriable) == ("stream_closed", 40, False)


# --- settings and which providers stream ---

def test_streaming_settings():
    assert timeouts.stream_idle_timeout_seconds({}) == 60.0
    assert timeouts.stream_idle_timeout_seconds({"LLM_STREAM_IDLE_TIMEOUT_SECONDS": "45"}) == 45.0
    for bad in ("", "0", "-3", "soon"):
        assert timeouts.stream_idle_timeout_seconds({"LLM_STREAM_IDLE_TIMEOUT_SECONDS": bad}) == 60.0
    assert timeouts.streaming_enabled({})
    for off in ("off", "false", "0", "no", " OFF "):
        assert not timeouts.streaming_enabled({"LLM_UPSTREAM_STREAMING": off})


def test_only_providers_that_document_include_usage_stream():
    request = {"model": "m", "stream_options": {"other": 1}}
    for provider in ("deepseek", "qwen", "nebius"):
        payload, idle = providers.streamed_payload(provider, request, 60.0)
        assert idle == 60.0
        assert payload["stream"] is True
        assert payload["stream_options"] == {"other": 1, "include_usage": True}
    for provider, idle_timeout in (("gemini", 60.0), ("deepseek", None)):
        payload, idle = providers.streamed_payload(provider, {**request, "stream": True}, idle_timeout)
        assert idle is None
        assert payload == {"model": "m"}


def test_a_streamed_call_reads_with_the_idle_timeout_and_a_plain_one_with_the_budget(monkeypatch):
    seen = []

    def fake_post(url, headers=None, json=None, timeout=None, **_):
        seen.append(timeout)
        return FakeResponse(200, completion(Step("success"), "m"))

    monkeypatch.setattr(upstream.requests, "post", fake_post)
    upstream.post_upstream("deepseek", "m", "u", {}, {}, 300.0, idle_timeout=60.0)
    upstream.post_upstream("deepseek", "m", "u", {}, {}, 30.0, idle_timeout=60.0)
    upstream.post_upstream("gemini", "m", "u", {}, {}, 300.0)

    assert seen == [(10.0, 60.0), (10.0, 30.0), (10.0, 300.0)]
