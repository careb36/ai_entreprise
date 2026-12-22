"""What the tool loop records about itself (issue #766, an audit of 108 runs):
a failed call keeps the start of its error text (``error``, redacted), the
run's evidence says how many rounds the loop used and whether it reached its
limit, a final answer that is only a tool call typed out as text is no
deliverable, and a fetch the host allowlist refused says so to the model and
on the observation."""

from __future__ import annotations

import hashlib
import importlib.util
import itertools
import json
import os
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest
from llm_proxy_client import LLMProxyClient
from mcp.server.mcpserver import MCPServer
from mcp_types import ToolAnnotations
from services.loop import answers
from services.loop.worker import execute as worker_execute
from services.tools import (
    developer_tools,
    mcp_tools,
    research_tools,
    result_spill,
    tool_history,
    workspace_edits,
)

MARKUP = '<tool_calls><invoke name="workspace__read">src/a.py</invoke></tool_calls>'


def _call(name, **arguments):
    return {
        "id": f"call_{name}",
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(arguments)},
    }


def _with_calls(*calls):
    message = {"role": "assistant", "content": None, "tool_calls": list(calls)}
    return {"choices": [{"message": message}]}


def _answer(text):
    message = {"role": "assistant", "content": text}
    return {"choices": [{"message": message}], "served_model": "m"}


class _Model:
    """A fake proxy: answers in order (the last one repeated), requests kept."""

    def __init__(self, answers_):
        self.answers = list(answers_)
        self.requests = []

    def chat(self, messages, model, role, bu_id=None, tools=None, tool_choice=None):
        self.requests.append({"tools": tools, "tool_choice": tool_choice})
        return self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]


def _research(http=None, hosts=None):
    def refuse_all(*_a, **_k):
        raise AssertionError("nothing may be sent")

    return research_tools.ResearchToolbox(
        hosts=research_tools.allowed_hosts(hosts or []), http=http or refuse_all
    )


# -- (1) a failed call keeps its error text -----------------------------------


def test_a_failed_workspace_call_records_the_daemon_s_error_text():
    def requester(subject, payload, timeout):
        raise developer_tools.DaemonReplyError(
            "no such folder: docs/missing\npassword = 'hunter2hunter2'"
        )

    box = developer_tools.WorkspaceToolbox(requester, "/project")
    model = _Model(
        [_with_calls(_call("workspace__list", path="docs/missing")), _answer("ok")]
    )
    _result, observations = mcp_tools.chat_with_tools(model, [], "m", "Developer", box)
    observation = observations[0]
    assert observation["is_error"] is True
    assert observation["error"].startswith("Error: no such folder: docs/missing")
    # Secret-looking lines are redacted, as in a read.
    assert "hunter2" not in observation["error"]
    assert "[line redacted" in observation["error"]


def test_the_error_text_is_cut_and_a_success_carries_none():
    def requester(subject, payload, timeout):
        if subject == "workspace.list":
            raise developer_tools.DaemonReplyError("x" * 2000)
        return {
            "path": "a.py",
            "text": "a = 1\n",
            "lines": 1,
            "sha256": "s",
            "bytes": 6,
        }

    box = developer_tools.WorkspaceToolbox(requester, "/project")
    model = _Model(
        [
            _with_calls(
                _call("workspace__list"), _call("workspace__read", path="a.py")
            ),
            _answer("ok"),
        ]
    )
    _result, (failed, read) = mcp_tools.chat_with_tools(
        model, [], "m", "Developer", box
    )
    assert len(failed["error"]) == mcp_tools.ERROR_EXCERPT_CHARS
    assert read["is_error"] is False and "error" not in read


def test_a_failed_research_call_records_its_error_text():
    url = "https://docs.python.org/3/x.html"

    def http(method, url_, body=None, timeout=20.0, allow_private=False):
        return 503, {}, b"down"

    model = _Model([_with_calls(_call("research__fetch", url=url)), _answer("ok")])
    _result, observations = mcp_tools.chat_with_tools(
        model, [], "m", "Architect", _research(http)
    )
    assert observations[0]["error"] == "Error: The page answered 503."


# -- (2) the rounds the loop used ---------------------------------------------


def test_a_loop_that_ends_early_records_its_rounds_not_exhausted():
    model = _Model(
        [
            _with_calls(_call("research__fetch", url="https://x.invalid/")),
            _answer("done"),
        ]
    )
    result, _obs = mcp_tools.chat_with_tools(
        model, [], "m", "Architect", _research(), max_rounds=4
    )
    assert result["tool_loop"] == {
        "rounds_used": 1,
        "rounds_max": 4,
        "rounds_exhausted": False,
    }


def test_a_loop_that_reaches_its_limit_records_it_exhausted():
    model = _Model([_with_calls(_call("research__fetch", url="https://x.invalid/"))])
    result, observations = mcp_tools.chat_with_tools(
        model, [], "m", "Architect", _research(), max_rounds=2
    )
    assert len(observations) == 2
    assert result["tool_loop"]["rounds_used"] == 2
    assert result["tool_loop"]["rounds_exhausted"] is True
    # The last request keeps the tools, none callable (issue #938); a call
    # made anyway is not run, and with no text it is no deliverable.
    assert [r["tool_choice"] for r in model.requests] == [None, None, "none"]
    assert result["tool_loop"]["calls_after_budget"] == ["research__fetch"]
    assert "budget ran out" in answers.llm_failure(result, "m")


def test_a_call_after_the_budget_is_dropped_and_the_text_delivered():
    last = _with_calls(_call("research__fetch", url="https://x.invalid/"))
    last["choices"][0]["message"]["content"] = "The deliverable."
    model = _Model(
        [_with_calls(_call("research__fetch", url="https://x.invalid/"))] + [last]
    )
    result, _obs = mcp_tools.chat_with_tools(
        model, [], "m", "Architect", _research(), max_rounds=1
    )
    assert (
        not mcp_tools.tool_calls_of(result) and answers.llm_failure(result, "m") is None
    )
    assert result["tool_loop"]["calls_after_budget"] == ["research__fetch"]


def test_the_rounds_go_on_the_run_s_evidence():
    agent = {
        "tool_calls": [],
        "tool_loop": {"rounds_used": 3, "rounds_max": 3, "rounds_exhausted": True},
    }
    evidence = workspace_edits.observe_tools({}, agent)
    assert (
        evidence["rounds_used"],
        evidence["rounds_max"],
        evidence["rounds_exhausted"],
    ) == (3, 3, True)
    early = {
        "tool_loop": {"rounds_used": 0, "rounds_max": 3, "rounds_exhausted": False}
    }
    assert workspace_edits.observe_tools({}, early)["rounds_exhausted"] is False
    # A run without the tool loop records nothing about rounds.
    assert "rounds_used" not in (workspace_edits.observe_tools({}, {}) or {})


# -- (3) a tool call written as text is no deliverable --------------------------


def test_a_tool_call_written_as_text_after_the_limit_is_not_a_deliverable():
    model = _Model(
        [
            _with_calls(_call("research__fetch", url="https://x.invalid/")),
            _with_calls(_call("research__fetch", url="https://x.invalid/")),
            _answer(MARKUP),
        ]
    )
    result, _obs = mcp_tools.chat_with_tools(
        model, [], "m", "Developer", _research(), max_rounds=2
    )
    assert model.requests[-1]["tools"] == model.requests[0]["tools"]
    reason = result["tool_loop"]["not_a_deliverable"]
    assert reason == (
        "the model's last answer was a tool call written as text; "
        "the tool budget had run out"
    )
    assert answers.llm_failure(result, "m") == f"No deliverable from m: {reason}"


def test_a_real_deliverable_after_the_limit_stays_one():
    deliverable = "```python path=src/a.py\nprint('a')\n```"
    model = _Model(
        [
            _with_calls(_call("research__fetch", url="https://x.invalid/")),
            _answer(deliverable),
        ]
    )
    result, _obs = mcp_tools.chat_with_tools(
        model, [], "m", "Developer", _research(), max_rounds=1
    )
    assert "not_a_deliverable" not in result["tool_loop"]
    assert answers.llm_failure(result, "m") is None


def test_the_worker_does_not_deliver_a_tool_call_written_as_text(monkeypatch):
    """``_execute_task`` takes it like an empty answer: an ``LLMCallError``
    with the reason, which the worker puts on the board."""
    box = _research()
    box.max_rounds = 1
    monkeypatch.setattr(developer_tools, "toolbox_for", lambda *a, **k: box)
    model = _Model(
        [
            _with_calls(_call("research__fetch", url="https://x.invalid/")),
            _answer(MARKUP),
        ]
    )
    monkeypatch.setattr(worker_execute, "LLMProxyClient", lambda base_url=None: model)
    agent = {"role": "Developer", "model": "m"}
    with pytest.raises(worker_execute.LLMCallError) as raised:
        worker_execute._execute_task(
            {"id": 7, "title": "Login", "description": "x"}, agent, "S1"
        )
    assert "tool call written as text" in str(raised.value)
    assert "the tool budget had run out" in str(raised.value)
    assert agent["tool_loop"]["rounds_exhausted"] is True


# -- (4) a fetch the allowlist refused says so ---------------------------------


def test_a_fetch_to_a_host_off_the_list_is_refused_and_says_so():
    model = _Model(
        [
            _with_calls(_call("research__fetch", url="https://evil.example/x")),
            _answer("ok"),
        ]
    )
    _result, observations = mcp_tools.chat_with_tools(
        model, [], "m", "Architect", _research()
    )
    observation = observations[0]
    assert observation["refused"] == "host not allowed"
    assert observation["allowed"] is False and observation["is_error"] is True
    assert observation["error"].startswith("Error: Refused: host not allowed")
    assert "'evil.example' is not on the company's list" in observation["error"]


def test_plain_http_to_a_listed_host_is_refused_for_its_scheme():
    box = _research()
    observation, text = box.call(
        _call("research__fetch", url="http://docs.python.org/3/"), 1
    )
    assert observation["refused"] == "host not allowed"
    assert "Refused: host not allowed" in text and "https only" in text


# --- replayed transcripts (issue #892) ---------------------------------------
# The e2e fake model serves the committed sample (scripts/e2e/replay/,
# recorded through the real proxy from DeepSeek's documented answer shapes)
# by role and call order; the real client and the real loop run against it.

REPO = Path(__file__).resolve().parents[2]
SAMPLE = REPO / "scripts" / "e2e" / "replay" / "deepseek_sample"


@pytest.fixture()
def tracker_box():
    """The tools the sample was recorded with, on a real in-process MCP server."""
    srv = MCPServer("tracker")

    @srv.tool(annotations=ToolAnnotations(read_only_hint=True))
    def search_issues(query: str, limit: int = 5) -> str:
        """Search the tracker."""
        return f"found {limit} issues for {query}"

    @srv.tool()
    def create_issue(title: str) -> str:
        """Open an issue."""
        return "opened"

    @srv.tool()
    def boom(x: str) -> str:
        raise RuntimeError("nope")

    box = mcp_tools.Toolbox([{"name": "tracker", "transport": "inproc", "server": srv}])
    yield box
    box.close()


@pytest.fixture()
def replayed(tmp_path):
    """Start the fake model in replay mode; yields ``start(override=None)``."""
    spec = importlib.util.spec_from_file_location(
        "e2e_fake_llm_892", REPO / "scripts" / "e2e" / "fake_llm.py"
    )
    fake = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fake)
    fake.VIOLATIONS_LOG = str(tmp_path / "violations.log")
    servers = []

    def start(override=None):
        fake.REPLAY = fake.llm_replay.Replay.from_dir(SAMPLE, override)
        server = ThreadingHTTPServer(("127.0.0.1", 0), fake.Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        client = LLMProxyClient(base_url=f"http://127.0.0.1:{server.server_port}")
        client.max_retries = 0
        return fake, client

    yield start
    for server in servers:
        fake.REPLAY.release.set()
        server.shutdown()
        server.server_close()


def _violations(fake) -> str:
    path = Path(fake.VIOLATIONS_LOG)
    return path.read_text() if path.exists() else ""


def _sample_user(role: str) -> list[dict]:
    line = (SAMPLE / f"{role}.jsonl").read_text().splitlines()[0]
    return json.loads(line)["request"]["messages"]


def test_a_replayed_round_sends_deepseek_s_reasoning_back(tracker_box, replayed):
    fake, client = replayed()
    result, observations = mcp_tools.chat_with_tools(
        client, _sample_user("Developer"), "deepseek-flash", "Developer", tracker_box
    )
    assert result["choices"][0]["message"]["content"].startswith("Fix the first issue")
    assert [o["tool"] for o in observations] == ["search_issues"]
    first = fake.REPLAY.received[0][2]["messages"]
    second = fake.REPLAY.received[1][2]["messages"]
    assert len(first) == 1
    sent = next(m for m in second if m["role"] == "assistant")
    assert sent["reasoning_content"].startswith(
        "The task asks for the open login issue"
    )
    assert fake.REPLAY.remaining().get("Developer") is None
    assert _violations(fake) == ""


def test_a_request_that_drops_the_reasoning_is_refused_not_answered(
    tracker_box, replayed
):
    fake, client = replayed()
    user = _sample_user("Developer")
    tools = [*tracker_box.schemas(), result_spill.READ_SCHEMA]
    first = client.chat(user, "deepseek-flash", "Developer", tools=tools)
    assistant = dict(first["choices"][0]["message"])
    assistant.pop("reasoning_content")
    call = assistant["tool_calls"][0]["id"]
    tool = {"role": "tool", "tool_call_id": call, "content": "found"}
    answer = client.chat(
        [*user, assistant, tool], "deepseek-flash", "Developer", tools=tools
    )
    assert answer["status_code"] == 500
    assert answer["detail"]["error"] == "replay_mismatch"
    assert "assistant+tool_calls" in _violations(fake)
    answer = client.chat(_sample_user("Developer"), "deepseek-flash", "Nobody")
    assert answer["status_code"] == 500 and answer["detail"]["error"] == "unknown_role"


def test_replayed_tool_arguments_cut_at_the_length_limit_are_an_error_result(
    tracker_box, replayed
):
    fake, client = replayed()
    result, observations = mcp_tools.chat_with_tools(
        client, _sample_user("Architect"), "deepseek-flash", "Architect", tracker_box
    )
    assert observations[0]["is_error"] is True
    assert observations[0]["reason"].startswith("malformed arguments")
    tool = next(
        m for m in fake.REPLAY.received[1][2]["messages"] if m["role"] == "tool"
    )
    assert tool["content"].startswith("Error: malformed arguments")
    assert result["choices"][0]["message"]["content"].startswith("Search for")
    assert _violations(fake) == ""


def test_a_replayed_empty_answer_after_a_length_cut_is_a_named_error(replayed):
    _fake, client = replayed()
    answer = client.chat(_sample_user("PO"), "deepseek-flash", "PO")
    assert answer["ok"] is False and answer["status_code"] == 502
    assert answer["detail"]["reason"] == "empty_content_reasoning_exhausted"


def test_the_sidecar_injects_a_5xx_before_the_recorded_call_and_a_hang(
    replayed, tmp_path
):
    ready = tmp_path / "hanging"
    override = tmp_path / "replay.override.json"
    override.write_text(
        json.dumps(
            {
                "patches": [
                    {
                        "role": "Developer",
                        "at": 0,
                        "mode": "insert",
                        "entry": {"kind": "http_error", "status": 503},
                    },
                    {
                        "role": "PO",
                        "at": 0,
                        "entry": {
                            "kind": "hang",
                            "seconds": 30,
                            "ready_file": str(ready),
                        },
                    },
                ]
            }
        )
    )
    fake, client = replayed(override)
    failed = client.chat(_sample_user("Developer"), "deepseek-flash", "Developer")
    assert failed["status_code"] == 503
    retried = client.chat(
        _sample_user("Developer"),
        "deepseek-flash",
        "Developer",
        tools=[
            {"type": "function", "function": {"name": n}}
            for n in (
                "tracker__boom",
                "tracker__create_issue",
                "tracker__search_issues",
                "results__read",
            )
        ],
    )
    assert retried["choices"][0]["message"]["tool_calls"]
    client.timeout = 1
    hung = client.chat(_sample_user("PO"), "deepseek-flash", "PO")
    assert hung["reason"] == "proxy_read_timeout" and ready.exists()
    assert fake.REPLAY.remaining() == {"Architect": 2, "Developer": 1, "SecOps": 1}
    with pytest.raises(fake.llm_replay.ReplayError, match="replay_unconsumed"):
        fake.REPLAY.assert_consumed()


def test_each_recorded_request_starts_with_the_one_before_it():
    """Issue #933: in the sample every tool round's request starts with the
    previous request byte for byte, tools included (one round per role, so
    no compaction either way): 76% of a later request is the earlier one,
    which a provider's prefix cache could serve."""
    shared = total = 0
    for path in sorted(SAMPLE.glob("*.jsonl")):
        sent = [
            json.dumps(json.loads(line)["request"].get("tools"), sort_keys=True)
            + "".join(
                json.dumps(m, sort_keys=True)
                for m in json.loads(line)["request"]["messages"]
            )
            for line in path.read_text().splitlines()
        ]
        for before, now in itertools.pairwise(sent):
            assert now.startswith(before), path.name
            shared, total = shared + len(before), total + len(now)
    assert total and 0.7 < shared / total < 0.8


# --- a stable prompt prefix (issue #933) -------------------------------------


class _Recorder:
    """A fake proxy that keeps every request's messages."""

    def __init__(self, answers_):
        self.answers, self.requests = list(answers_), []

    def chat(self, messages, model, role, bu_id=None, tools=None, tool_choice=None):
        self.requests.append({"messages": list(messages), "tools": tools})
        return self.answers.pop(0)


class _Sized:
    """A toolbox whose every call returns 6000 characters, cut to 4000 with a
    spill handle as ``Toolbox.call`` does."""

    max_rounds, result_max_chars = 15, 4000

    def schemas(self):
        return [{"type": "function", "function": {"name": "t__get", "parameters": {}}}]

    def call(self, call, round_no):
        text = f"{call['id']} " + "".join(f"line {n}\n" for n in range(800))[:6000]
        observation = {"server": "t", "tool": "get", "round": round_no}
        observation.update(result_sha256=hashlib.sha256(text.encode()).hexdigest())
        return observation, result_spill.fit(text, 4000, observation)


def _long_loop(watermark, monkeypatch):
    """15 rounds of two calls each (about 8000 characters a round), the
    requests serialized as the provider receives their messages."""
    monkeypatch.setattr(mcp_tools.settings, "TOOL_HISTORY_COMPACT_AT_CHARS", watermark)
    answers = [
        _with_calls(
            *({**_call("t__get", n=f"{r}.{i}"), "id": f"c{r}.{i}"} for i in (1, 2))
        )
        for r in range(1, 16)
    ]
    model = _Recorder([*answers, _answer("done")])
    _result, observations = mcp_tools.chat_with_tools(
        model, [], "m", "Developer", _Sized()
    )
    sent = [
        "".join(json.dumps(m, sort_keys=True) for m in r["messages"])
        for r in model.requests
    ]
    return model, observations, sent


def _cache_share(sent):
    """Characters each request shares, from its start, with the one before it,
    over all characters sent: what a prefix cache could have served."""
    shared = sum(len(os.path.commonprefix([a, b])) for a, b in itertools.pairwise(sent))
    return shared / sum(len(s) for s in sent)


def test_the_history_changes_only_at_a_compaction_so_the_prefix_stays_stable(
    monkeypatch,
):
    """Issue #933: compacting every round rewrote the round that had just aged,
    so each request from the fifth on broke the provider's prefix cache. At a
    high watermark the history is only appended to between compactions."""
    breaks, shares, records = {}, {}, {}
    for watermark in (0, 96000):
        model, observations, sent = _long_loop(watermark, monkeypatch)
        breaks[watermark] = [
            n for n in range(1, len(sent)) if not sent[n].startswith(sent[n - 1])
        ]
        shares[watermark] = _cache_share(sent)
        records[watermark] = [o["result_sha256"] for o in observations]
    assert len(breaks[0]) == 12  # Every request from round 5 on, and the final.
    assert len(breaks[96000]) == 1  # One compaction, before round 13's request.
    # What a prefix cache could serve, in characters: 18% before, 80% after.
    assert shares[0] < 0.2 and shares[96000] > 0.75
    # The evidence is the same either way; a compacted line names its handle.
    assert records[0] == records[96000] and len(records[0]) == 30
    tools = [m for m in model.requests[-1]["messages"] if m.get("role") == "tool"]
    assert tools[0]["content"].startswith(tool_history.PREFIX)
    assert "results__read handle=r1-" in tools[0]["content"]
    assert tool_history.ROUND_NOTE not in tools[1]["content"]  # Gone with its round.
    assert "[Tool round 15 of 15" in tools[-1]["content"]
    # Below the watermark nothing is touched, the round notes included.
    history = [{"role": "tool", "content": "x" + mcp_tools.round_note(1, 15)}]
    assert tool_history.compress(history, [(0, 1, {})], 9, 3, 0, 96000) == 0
    assert history[0]["content"].endswith(
        "stop calling tools and give the complete deliverable.]"
    )
