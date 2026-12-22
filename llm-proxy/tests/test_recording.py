"""Recording chat exchanges for keyless replay (issue #892, ``recording.py``).

Off unless ``LLM_RECORD_DIR`` is set; on, one JSON line per exchange in the
role's file, in call order, bodies only, keys redacted, size bounded.

The committed sample (``scripts/e2e/replay/deepseek_sample``) was recorded
through this proxy with DeepSeek's documented answer shapes as the upstream
(no key was used). The last test feeds the proxy each recorded upstream
answer again and checks it still makes the recorded response of it: the
sample stays what the real proxy says, not what someone wrote by hand.
"""

import json
from pathlib import Path

import pytest
import recording
import upstream as upstream_module
from conftest import FakeResponse
from fault_server import FaultServer, Step, completion

SAMPLE = Path(__file__).resolve().parents[2] / "scripts" / "e2e" / "replay" / "deepseek_sample"
KEY = "sk-" + "a" * 32
TOKEN = "internal-shared-value-0123"


def _answer(content="hello", **message):
    return FakeResponse(200, {"choices": [{"message": {"role": "assistant", "content": content, **message},
                                           "finish_reason": "stop"}], "usage": {"total_tokens": 12}})


@pytest.fixture()
def recorder(proxy, monkeypatch, tmp_path):
    monkeypatch.setattr(proxy, "DEEPSEEK_API_KEY", KEY)
    monkeypatch.setenv("LLM_PROXY_INTERNAL_TOKEN", TOKEN)
    made = []

    def make(max_bytes=None):
        rec = recording.install(proxy.app, upstream_module, lambda: [proxy._configured_key("deepseek")],
                                directory=str(tmp_path / "rec"), max_bytes=max_bytes)
        made.append(rec)
        return rec

    yield make
    for rec in made:
        rec.uninstall()


def _chat(client, role, content, **extra):
    return client.post("/v1/chat/completions",
                       json={"model": "deepseek-flash", "messages": [{"role": "user", "content": content}], **extra},
                       headers={"X-Agent-Role": role, "Authorization": "Bearer header-only-value-99",
                                "X-Internal-Token": TOKEN})


def _lines(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def test_recording_is_off_unless_the_directory_is_set(proxy, monkeypatch):
    monkeypatch.delenv("LLM_RECORD_DIR", raising=False)
    before = upstream_module.post_upstream
    assert recording.install(proxy.app, upstream_module, list) is None
    assert upstream_module.post_upstream is before


def test_each_role_s_calls_are_lines_in_order_with_bodies_only_and_keys_redacted(
        client, upstream, recorder, tmp_path):
    recorder()
    upstream.set("deepseek", [_answer("first", reasoning_content="think"), _answer("second"), _answer("qa")])
    leaked = f"my key is {KEY} and the token {TOKEN}"
    assert _chat(client, "Developer", leaked).status_code == 200
    assert _chat(client, "Developer", "again").status_code == 200
    assert _chat(client, "QA", "review").status_code == 200

    rec = tmp_path / "rec"
    assert sorted(p.name for p in rec.iterdir()) == ["Developer.jsonl", "QA.jsonl"]
    dev = _lines(rec / "Developer.jsonl")
    assert [(r["role"], r["call"]) for r in dev] == [("Developer", 0), ("Developer", 1)]
    assert dev[0]["format"] == recording.FORMAT
    assert dev[0]["response"]["status"] == 200
    # The provider's raw answer, before the proxy added its own fields.
    raw = dev[0]["upstream"][0]
    assert raw["status"] == 200 and raw["provider"] == "deepseek"
    assert raw["body"]["choices"][0]["message"]["reasoning_content"] == "think"
    assert "served_model" not in raw["body"] and dev[0]["response"]["body"]["served_model"]
    text = "".join(p.read_text() for p in rec.iterdir())
    for secret in (KEY, TOKEN, "header-only-value-99", "Authorization"):
        assert secret not in text
    assert dev[0]["request"]["messages"][0]["content"] == f"my key is {recording.REDACTED} and the token {recording.REDACTED}"


def test_a_failed_call_is_recorded_with_the_provider_s_error(client, upstream, recorder, tmp_path):
    recorder()
    upstream.set("deepseek", FakeResponse(503, {"error": {"message": "busy"}}))
    assert _chat(client, "PO", "plan").status_code == 502
    (line,) = _lines(tmp_path / "rec" / "PO.jsonl")
    assert line["response"]["status"] == 502
    assert {u["status"] for u in line["upstream"]} == {503} and all("error" in u for u in line["upstream"])


def test_the_directory_is_bounded_and_the_answer_goes_out_all_the_same(client, upstream, recorder, tmp_path):
    recorder(max_bytes=3000)
    upstream.set("deepseek", _answer("x" * 400))
    for _ in range(5):
        assert _chat(client, "Developer", "go").status_code == 200
    size = (tmp_path / "rec" / "Developer.jsonl").stat().st_size
    assert size <= 3000
    assert 1 <= len(_lines(tmp_path / "rec" / "Developer.jsonl")) < 5


def test_the_uninstalled_recorder_leaves_the_proxy_as_it_was(proxy, recorder):
    before = upstream_module.post_upstream
    hooks = list(proxy.app.after_request_funcs.get(None, []))
    recorder().uninstall()
    assert upstream_module.post_upstream is before
    assert proxy.app.after_request_funcs.get(None, []) == hooks


def test_role_names_become_safe_file_names():
    assert recording.role_file("Developer") == "Developer.jsonl"
    assert recording.role_file("../../etc/passwd") == "etc_passwd.jsonl"
    assert recording.role_file("") == "unknown.jsonl"


def _essentials(body):
    if "choices" not in body:
        return {k: body.get(k) for k in ("error", "reason")}
    choice = body["choices"][0]
    message = choice["message"]
    calls = [(c["function"]["name"], c["function"]["arguments"]) for c in message.get("tool_calls") or []]
    return {"finish": choice.get("finish_reason"), "content": message.get("content"),
            "reasoning": message.get("reasoning_content"), "calls": calls}


@pytest.mark.parametrize("path", sorted(SAMPLE.glob("*.jsonl")), ids=lambda p: p.stem)
def test_the_committed_sample_is_what_the_proxy_makes_of_its_upstream_answers(client, upstream, path):
    for record in _lines(path):
        upstream.set("deepseek", [FakeResponse(u["status"], u["body"]) for u in record["upstream"]])
        resp = client.post("/v1/chat/completions", json=record["request"],
                           headers={"X-Agent-Role": record["role"]})
        assert resp.status_code == record["response"]["status"]
        assert _essentials(resp.get_json()) == _essentials(record["response"]["body"])


def test_the_sample_holds_the_cases_real_output_carries():
    lines = {p.stem: _lines(p) for p in SAMPLE.glob("*.jsonl")}
    dev0 = lines["Developer"][0]["response"]["body"]["choices"][0]["message"]
    assert dev0["reasoning_content"] and dev0["tool_calls"]
    # The next round sends the reasoning back, as DeepSeek requires.
    sent = [m for m in lines["Developer"][1]["request"]["messages"] if m["role"] == "assistant"]
    assert sent[0]["reasoning_content"] == dev0["reasoning_content"]
    cut = lines["Architect"][0]["response"]["body"]["choices"][0]
    assert cut["finish_reason"] == "length"
    with pytest.raises(ValueError):
        json.loads(cut["message"]["tool_calls"][0]["function"]["arguments"])
    assert lines["PO"][0]["response"]["body"]["reason"] == "empty_content_reasoning_exhausted"
    assert lines["PO"][0]["upstream"][0]["body"]["choices"][0]["finish_reason"] == "length"
    assert "DSML" in lines["SecOps"][0]["upstream"][0]["body"]["choices"][0]["message"]["content"]
    assert lines["SecOps"][0]["response"]["body"]["inline_tool_calls"]


def test_a_streamed_call_is_recorded_as_the_reassembled_answer(proxy, recorder, tmp_path, monkeypatch):
    """With streaming on (issue #916) ``post_upstream`` takes ``idle_timeout``:
    the recorder passes it on, and the line holds the answer read back from
    the stream, over a real socket."""
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(proxy, "LLM_UPSTREAM_STREAMING", True)
    monkeypatch.setattr(proxy, "LLM_STREAM_IDLE_TIMEOUT_SECONDS", 1.0)
    monkeypatch.setattr(proxy, "LLM_UPSTREAM_TIMEOUT_SECONDS", 10.0)
    recorder()
    step = Step("success", text="the answer", reasoning="first think", pieces=4)
    with FaultServer([step]) as server:
        monkeypatch.setattr(proxy, "DEEPSEEK_PROXY_URL", server.base_url)
        resp = proxy.app.test_client().post(
            "/v1/chat/completions", headers={"X-Agent-Role": "Developer", "X-Internal-Token": TOKEN},
            json={"model": "deepseek-v4-pro", "messages": [{"role": "user", "content": "go"}]})
    assert resp.status_code == 200, resp.get_json()
    assert server.received[0].body["stream"] is True
    (line,) = _lines(tmp_path / "rec" / "Developer.jsonl")
    assert line["upstream"][0]["status"] == 200
    assert line["upstream"][0]["body"] == completion(step, "deepseek-v4-pro")
    message = line["response"]["body"]["choices"][0]["message"]
    assert (message["content"], message["reasoning_content"]) == ("the answer", "first think")
