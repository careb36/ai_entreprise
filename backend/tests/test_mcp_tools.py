"""MCP tools in a task: discovery, the bounded loop, the record and the risk.

The server is a real MCP server in this process (``mcp.server.mcpserver``),
reached through the same client code production uses; the model is a fake
proxy that answers with tool calls and then with content.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

import worker_stages
from mcp.server.mcpserver import MCPServer
from mcp_types import ToolAnnotations
from models.agent_run import AgentRun
from models.company import Company
from models.mcp import McpServer
from services.evidence import risk
from services.evidence.verification import check_risk_tier, check_tools_used
from services.loop.worker import execute as worker_execute
from services.loop.worker import record as worker_record
from services.tools import mcp_config, mcp_tools, tool_history

SECRET = "s3cret-token-value"


def _server() -> MCPServer:
    srv = MCPServer("tracker")

    @srv.tool(annotations=ToolAnnotations(read_only_hint=True))
    def search_issues(query: str, limit: int = 5) -> str:
        """Search the tracker."""
        return f"found {limit} issues for {query} (token {SECRET})"

    @srv.tool()
    def create_issue(title: str) -> str:
        """Open an issue."""
        return "x" * 10_000

    @srv.tool()
    def boom(x: str) -> str:
        raise RuntimeError("nope")

    return srv


@pytest.fixture()
def toolbox():
    box = mcp_tools.Toolbox(
        [
            {
                "name": "tracker",
                "transport": "inproc",
                "server": _server(),
                "env": {"TOKEN": SECRET},
            }
        ],
        result_max_chars=500,
    )
    yield box
    box.close()


class _Model:
    """A fake proxy: answers in order, remembering what it was asked."""

    def __init__(self, answers):
        self.answers = list(answers)
        self.requests = []

    def chat(self, messages, model, role, bu_id=None, tools=None):
        self.requests.append({"messages": list(messages), "tools": tools})
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        return answer


def _call(name, **arguments):
    return {
        "id": f"call_{name}",
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(arguments)},
    }


def _answer_with_calls(*calls):
    return {
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": list(calls),
                }
            }
        ]
    }


def _answer(text):
    return {
        "choices": [{"message": {"role": "assistant", "content": text}}],
        "served_model": "m",
    }


def test_the_toolbox_lists_the_server_s_tools_in_openai_shape(toolbox):
    schemas = toolbox.schemas()
    names = [s["function"]["name"] for s in schemas]
    assert names == ["tracker__boom", "tracker__create_issue", "tracker__search_issues"]
    search = next(
        s for s in schemas if s["function"]["name"] == "tracker__search_issues"
    )
    assert search["type"] == "function"
    assert search["function"]["description"] == "Search the tracker."
    assert search["function"]["parameters"]["required"] == ["query"]
    assert toolbox.tools["tracker__search_issues"]["read_only"] is True
    assert toolbox.tools["tracker__create_issue"]["read_only"] is False
    assert toolbox.unavailable == {}


def test_the_loop_runs_the_calls_records_them_and_returns_the_final_answer(toolbox):
    model = _Model(
        [
            _answer_with_calls(_call("tracker__search_issues", query="auth")),
            _answer("done"),
        ]
    )
    rounds = []
    result, observations = mcp_tools.chat_with_tools(
        model,
        [{"role": "user", "content": "do it"}],
        "m",
        "Developer",
        toolbox,
        on_round=lambda r, calls: rounds.append(len(calls)),
    )
    assert result["choices"][0]["message"]["content"] == "done"
    assert rounds == [1]
    assert len(observations) == 1
    obs = observations[0]
    assert (obs["server"], obs["tool"], obs["arguments"]) == (
        "tracker",
        "search_issues",
        {"query": "auth"},
    )
    assert obs["is_error"] is False and obs["read_only"] is True and obs["round"] == 1
    assert (
        obs["result_sha256"] and obs["result_chars"] > 0 and obs["truncated"] is False
    )
    # The first request carried the tools, the second the call and its masked result.
    assert model.requests[0]["tools"] and model.requests[1]["tools"]
    tool_message = model.requests[1]["messages"][-1]
    assert (
        tool_message["role"] == "tool"
        and tool_message["tool_call_id"] == "call_tracker__search_issues"
    )
    assert "found 5 issues for auth" in tool_message["content"]
    assert SECRET not in tool_message["content"] and "***" in tool_message["content"]
    assert (
        model.requests[1]["messages"][-2]["tool_calls"][0]["id"]
        == "call_tracker__search_issues"
    )


def test_a_long_result_is_cut_for_the_model_and_the_record_says_so(toolbox):
    whole = hashlib.sha256(b"x" * 10_000).hexdigest()
    handle = f"r1-{whole[:12]}"  # Issue #897: head, tail and a handle.
    model = _Model(
        [
            _answer_with_calls(_call("tracker__create_issue", title="t")),
            _answer_with_calls(_call("results__read", handle=handle, offset=9990)),
            _answer("ok"),
        ]
    )
    _result, observations = mcp_tools.chat_with_tools(
        model, [], "m", "Developer", toolbox
    )
    assert observations[0]["truncated"] is True
    assert observations[0]["result_chars"] == 10_000
    assert observations[0]["result_sha256"] == whole
    assert observations[0]["spill"]["handle"] == handle
    assert "results__read" in [
        t["function"]["name"] for t in model.requests[0]["tools"]
    ]
    content = model.requests[1]["messages"][-1]["content"]
    result, note = content.split(tool_history.ROUND_NOTE)
    assert len(result) <= 500 and "\n\n[...]\n\n" in result and handle in result
    assert note.startswith("1 of ")
    read = observations[1]
    assert (read["server"], read["tool"], read["is_error"]) == (
        "results",
        "read",
        False,
    )
    assert read["spill_read"] == {
        "handle": handle,
        "offset": 9990,
        "end": 10_000,
        "chars": 10_000,
        "sha256": whole,
    }
    assert "x" * 10 in model.requests[2]["messages"][-1]["content"]


def test_a_call_repeated_with_the_same_arguments_draws_a_reminder(toolbox):
    calls = [
        _call("tracker__search_issues", query="auth", limit=2),
        _call("tracker__search_issues", limit=2, query="auth"),
        _call("tracker__search_issues", query="auth", limit=2),
    ]
    model = _Model([_answer_with_calls(c) for c in calls] + [_answer("ok")])
    result, observations = mcp_tools.chat_with_tools(
        model, [], "m", "Developer", toolbox, max_rounds=5
    )
    third = model.requests[3]["messages"]
    assert "repeating the exact same tool call" in third[-1]["content"]
    # Earlier results are not edited: the prefix sent before stays as it was.
    assert third[: len(model.requests[2]["messages"])] == model.requests[2]["messages"]
    assert [o.get("repeat_count") for o in observations] == [None, 2, 3]
    chain = result["tool_loop"]["repeat_chain"]
    assert chain["longest"]["count"] == 3 and chain["reminders"][0]["level"] == "gentle"
    assert result["choices"][0]["message"]["content"] == "ok"  # Never vetoed.


def test_the_last_result_of_each_round_says_where_the_budget_stands(toolbox):
    model = _Model(
        [
            _answer_with_calls(_call("tracker__create_issue", title="a")),
            _answer_with_calls(
                _call("tracker__create_issue", title="b"),
                _call("tracker__create_issue", title="c"),
            ),
            _answer("ok"),
        ]
    )
    mcp_tools.chat_with_tools(model, [], "m", "Developer", toolbox, max_rounds=3)
    tools = [m for m in model.requests[2]["messages"] if m.get("role") == "tool"]
    # One note per round, on its last result: round 2's first result has none.
    assert tool_history.ROUND_NOTE not in tools[1]["content"]
    assert tools[2]["content"].endswith(
        "[Tool round 2 of 3: 1 left. Read only what the answer still needs, "
        "then give the complete deliverable.]"
    )


def test_the_round_note_warns_as_the_budget_closes():
    assert "When you have what you need" in mcp_tools.round_note(1, 15)
    assert "2 left" in mcp_tools.round_note(13, 15)
    assert "this was the last one" in mcp_tools.round_note(15, 15)


def test_a_failing_tool_an_unknown_tool_and_bad_arguments_are_error_results(toolbox):
    model = _Model(
        [
            _answer_with_calls(
                _call("tracker__boom", x="1"),
                _call("tracker__missing"),
                {
                    "id": "c3",
                    "function": {
                        "name": "tracker__search_issues",
                        "arguments": "{not json",
                    },
                },
            ),
            _answer("ok"),
        ]
    )
    _result, observations = mcp_tools.chat_with_tools(
        model, [], "m", "Developer", toolbox
    )
    assert [o["is_error"] for o in observations] == [True, True, True]
    assert observations[1]["reason"] == "unknown tool"
    assert observations[2]["reason"].startswith("malformed arguments")
    texts = [m["content"] for m in model.requests[1]["messages"] if m["role"] == "tool"]
    assert "Error executing tool boom" in texts[0]
    assert texts[1].startswith("Unknown tool")
    assert texts[2].startswith("Error: malformed arguments")


def test_the_rounds_are_capped_and_the_last_request_carries_no_tools(toolbox):
    model = _Model([_answer_with_calls(_call("tracker__search_issues", query="q"))])
    result, observations = mcp_tools.chat_with_tools(
        model, [], "m", "Developer", toolbox, max_rounds=2
    )
    assert len(observations) == 2
    assert [r["tools"] is not None for r in model.requests] == [True, True, False]
    assert model.requests[-1]["messages"][-1] == {
        "role": "user",
        "content": mcp_tools.ROUNDS_EXHAUSTED_NOTE,
    }
    # The capped answer is whatever the model said last, tool calls included.
    assert mcp_tools.tool_calls_of(result)


def test_an_unreachable_server_is_named_and_the_task_goes_on_without_tools():
    box = mcp_tools.Toolbox(
        [
            {
                "name": "gone",
                "transport": "stdio",
                "command": "/nonexistent/mcp-server",
                "args": [],
            }
        ],
        connect_timeout=5,
    )
    try:
        assert box.schemas() == []
        assert list(box.unavailable) == ["gone"]
        model = _Model([_answer("plain")])
        result, observations = mcp_tools.chat_with_tools(
            model, [{"role": "user", "content": "x"}], "m", "Dev", box
        )
        assert result["choices"][0]["message"]["content"] == "plain"
        assert observations == [] and model.requests[0]["tools"] is None
    finally:
        box.close()


def test_without_a_toolbox_the_call_is_the_plain_one(monkeypatch):
    class _Plain:
        def chat(self, messages, model, role, bu_id=None):
            return _answer("plain")

    result, observations = mcp_tools.chat_with_tools(_Plain(), [], "m", "Dev", None)
    assert result["choices"][0]["message"]["content"] == "plain" and observations == []


def test_summary_counts_calls_per_tool_and_errors():
    calls = [
        {"server": "t", "tool": "a", "is_error": False},
        {"server": "t", "tool": "a", "is_error": True},
        {"server": "u", "tool": "b", "is_error": False},
    ]
    assert (
        mcp_tools.summarize(calls)
        == "3 MCP tool call(s): t.a ×2, u.b; 1 returned an error"
    )
    assert mcp_tools.summarize([]) == "no MCP tool calls"


def test_the_verifier_records_the_calls_and_a_writing_tool_raises_the_tier():
    run = AgentRun(
        company_id=1,
        external_ref="x",
        producer="p",
        artifact_digest="d",
        artifact_size=1,
        claims={"files": ["src/a.py"]},
    )
    calls = [
        {"server": "t", "tool": "search", "is_error": False, "read_only": True},
        {"server": "t", "tool": "create", "is_error": False, "read_only": False},
        {"server": "t", "tool": "delete", "is_error": True, "read_only": False},
    ]
    used = check_tools_used({"tool_calls": calls})
    assert used["outcome"] == "pass" and used["calls"] == calls
    assert used["observation"].startswith("3 MCP tool call(s)")
    tier = check_risk_tier(run, {"tool_calls": calls})
    assert tier["outcome"] == "pass" and tier["tier"] == "medium"
    assert tier["reasons"] == ["MCP tools without a read-only annotation ran: t.create"]
    read_only = check_risk_tier(run, {"tool_calls": calls[:1]})
    assert read_only["tier"] == "low" and read_only["reasons"] == []
    high = risk.raise_for_tool_calls(
        {"tier": "high", "reasons": ["authentication: app/auth.py"]}, calls
    )
    assert high["tier"] == "high" and len(high["reasons"]) == 2


def test_the_loader_takes_the_company_s_enabled_servers_for_the_role(
    sqlite_session, monkeypatch
):
    from egress_fakes import FakeResolver
    from services.platform import egress

    monkeypatch.setattr(egress, "RESOLVER", FakeResolver())
    company = Company(company_name="MCP Co")
    sqlite_session.add(company)
    sqlite_session.commit()
    rows = mcp_config.upsert_servers(
        sqlite_session,
        company.id,
        mcp_config.parse_mcp_servers(
            {
                "mcpServers": {
                    "docs": {"url": "https://docs.example/mcp"},
                    "qa-only": {"url": "https://qa.example/mcp", "roles": ["QA"]},
                    "off": {"url": "https://off.example/mcp", "enabled": False},
                }
            }
        ),
        "manager@example.com",
    )
    assert [r.name for r in rows] == ["docs", "qa-only", "off"]
    for_dev = mcp_config.servers_for_role(sqlite_session, company.id, "Developer")
    assert [r.name for r in for_dev] == ["docs"]
    for_qa = mcp_config.servers_for_role(sqlite_session, company.id, "qa")
    assert [r.name for r in for_qa] == ["docs", "qa-only"]
    box = mcp_tools.Toolbox.load(
        company.id, "Developer", engine=sqlite_session.get_bind()
    )
    assert box is not None and list(box.specs) == ["docs"]
    assert (
        mcp_tools.Toolbox.load(
            company.id + 999, "Developer", engine=sqlite_session.get_bind()
        )
        is None
    )
    assert mcp_tools.Toolbox.load(None, "Developer") is None
    assert isinstance(rows[0], McpServer)


def test_the_worker_records_the_calls_as_evidence_beside_the_claims(
    monkeypatch, sqlite_session
):
    """``_execute_task`` keeps the observations on the agent, and the run's
    verification carries them as ``tools_used`` apart from the claims."""
    box = mcp_tools.Toolbox(
        [{"name": "tracker", "transport": "inproc", "server": _server()}]
    )
    monkeypatch.setattr(
        mcp_tools.Toolbox, "load", classmethod(lambda cls, *a, **k: box)
    )
    model = _Model(
        [
            _answer_with_calls(_call("tracker__search_issues", query="login")),
            _answer("```python path=src/login.py\nprint('hi')\n```\nDone."),
        ]
    )
    monkeypatch.setattr(worker_execute, "LLMProxyClient", lambda base_url=None: model)
    agent = {"role": "Developer", "model": "m"}
    content = worker_execute._execute_task(
        {"id": 7, "title": "Login", "description": "x"}, agent, "S1"
    )
    assert "Done." in content
    assert agent["tool_calls"][0]["tool"] == "search_issues"
    assert (
        model.requests[0]["tools"]
        and "Login" in model.requests[0]["messages"][1]["content"]
    )

    company = Company(company_name="Evidence Co")
    sqlite_session.add(company)
    sqlite_session.commit()
    worker_stages.use_engine(monkeypatch, sqlite_session.get_bind())
    recorded = worker_record._record_task_run(
        {"id": 7, "title": "Login"},
        agent,
        {"id": 1, "company_id": company.id},
        content,
        [{"path": "src/login.py", "content": "print('hi')\n"}],
        None,
    )
    assert recorded is not None
    verification = worker_record._latest_task_verification(company.id, 7)
    names = [c["name"] for c in verification.checks]
    assert "tools_used" in names
    used = next(c for c in verification.checks if c["name"] == "tools_used")
    assert (
        used["calls"][0]["tool"] == "search_issues"
        and used["calls"][0]["read_only"] is True
    )
    assert verification.evidence["tool_calls"] == agent["tool_calls"]
    run = sqlite_session.get(AgentRun, recorded[0])
    assert "tool_calls" not in (run.claims or {})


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
        return observation, mcp_tools.result_spill.fit(text, 4000, observation)


def _long_loop(watermark, monkeypatch):
    """15 rounds of two calls each (about 8000 characters a round), the
    requests serialized as the provider receives their messages."""
    monkeypatch.setattr(mcp_tools.settings, "TOOL_HISTORY_COMPACT_AT_CHARS", watermark)
    answers = [
        _answer_with_calls(
            *({**_call("t__get", n=f"{r}.{i}"), "id": f"c{r}.{i}"} for i in (1, 2))
        )
        for r in range(1, 16)
    ]
    model = _Model([*answers, _answer("done")])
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
